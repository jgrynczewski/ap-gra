"""Kompan's correspondence (stage 5) with a fake AI, a fake Gmail and mails
made here - no internet, no key, no cost."""

import email
import email.policy
import json
import sys
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kompan.poczta import (AD_TOPIC, CLOSED, FROM, MAX_PER_CHECK, NEW, PART_LINES, TO, WAITING,  # noqa: E402
                           Checker, Inbox, attachments_text, html_text, mail_lines, no_reply, parse, parts,
                           quote_history, sender_confirmed, strip_quotes, title_of)
from kompan.rozmowa import (CZYTANIE, LETTER_LATER, NEXT as GO_ON, PRZEKAZ, PYTANIE, SEND,  # noqa: E402
                            THATS_ALL, YES, ZMIEN_TEMAT, asks_for_mail, mail_refusal)
from kompan.skills.letters import (END, LETTER_GO_ON, NEW_LETTER, QUESTION, REQUEST,  # noqa: E402
                                   SOMEONE_ELSE, WHO_ASK, LetterSession)
from kompan.skrzynka import (AGAIN, ALL_READ, EARLIER, ENOUGH, FORWARD, KONIEC, LATER, LETTER_BUTTON,  # noqa: E402
                             LISTEN_AGAIN, NEXT, NEXT_RECORDING, NO_REPLY, NOTHING,
                             POCZTA, REPLY, ROZMOWA, WRITE, announcement, entry_news, names_short, pages,
                             postponed_news, reminder)
from kompan.skrzynka import Mailbox as Mailbox_  # noqa: E402  (Mailbox: the fake one, from test_kompan)
from kompan.poczta import names_and  # noqa: E402
from test_kompan import Mailbox, make, said, texts  # noqa: E402

try:
    from fastapi.testclient import TestClient

    from kompan.app import app
except ImportError:
    TestClient = None

GOOD = "mx.google.com; dkim=pass header.i=@example.com; spf=pass smtp.mailfrom=mama@example.com; dmarc=pass"


def mail(sender="mama@example.com", subject="Obiad", body="Przyjdziesz w niedzielę?", reply_to="",
         auth=GOOD, html=None, message_id=None, attachments=(), headers=None, name="Mama"):
    message = EmailMessage()
    for header, value in (headers or {}).items():
        message[header] = value
    message["From"], message["To"], message["Subject"] = f"{name} <{sender}>", "kompan@gmail.com", subject
    message["Message-ID"] = message_id or f"<{abs(hash((sender, subject, body)))}@example.com>"
    message["Date"] = "Sun, 15 Nov 2026 17:40:00 +0000"
    if auth:
        message["Authentication-Results"] = auth
    if reply_to:
        message["In-Reply-To"] = reply_to
        message["References"] = reply_to
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype="html")
    for name in attachments:
        message.add_attachment(b"x", maintype="image", subtype="jpeg", filename=name)
    return bytes(message)


def people(data, user="Radek"):
    (data / "osoby.json").write_text(json.dumps({"uzytkownik": user, "osoby": [
        {"imie": "Mama", "email": "mama@example.com", "wiadomosci": True},
        {"imie": "Jurek", "email": "jurek@example.com", "wiadomosci": True},
        {"imie": "Sąsiad", "email": "sasiad@example.com", "wiadomosci": True}]}),
        encoding="utf-8")


def setup(*answers):
    data = Path(tempfile.mkdtemp())
    people(data)
    mailbox = Mailbox()
    kompan, client = make(*answers, data=data, send=mailbox)
    return kompan, client, mailbox


SHOW = "To wszystko, pokaż list"


def letter(message, title="List", unanswered=()):
    """What the AI of Listy says to get to a letter (ablelab-plany #145: replies
    are written in Listy): the summary, "Dopisujemy coś jeszcze?", the letter."""
    proposed = said("Dobrze.", "Dalej", "Koniec", letter=True, title=title, message=message)
    proposed["przekaz"]["unanswered"] = list(unanswered)
    return [said("Czyli list taki, jak ustaliliśmy, tak?", summary=True, letter=True, title=title),
            said("Dopisujemy coś jeszcze?", SHOW, "Coś od siebie", letter=True, title=title), proposed]


def choose(session, text):
    """Choose the button with this text."""
    view = session.view()
    buttons = view["opcje"] + view["stale"]
    session.answer(next(b["numer"] for b in buttons if b["tekst"] == text))
    return session.view()


def to_confirmation(session, *stages):
    """The stages of Listy (by default Tak: who it is for), Tak under the
    summary, "To wszystko, pokaż list": the letter to confirm."""
    for text in stages or (YES,):
        choose(session, text)
    choose(session, YES)
    return choose(session, SHOW)


def opening(client, call=0):
    """The first message to the AI in this call."""
    first = client.calls[call]["messages"][0]["content"]
    return first if isinstance(first, str) else first[0]["text"]


class ReadingTest(unittest.TestCase):
    def test_quotes_and_signatures_are_cut(self):
        text = ("Dobrze, przyjdę.\n\nPozdrawiam\n\nWysłane z iPhone'a\n\n"
                "W dniu niedz., 15 lis 2026 o 18:40 Kompan <kompan@gmail.com>\nnapisał(a):\n> Radek przekazuje...")
        self.assertEqual(strip_quotes(text), "Dobrze, przyjdę.\n\nPozdrawiam")
        self.assertEqual(strip_quotes("Tak.\n-- \nJan Kowalski\ntel. 123"), "Tak.")
        self.assertEqual(strip_quotes("OK\n\nOn Sun, Nov 15, 2026 at 6:40 PM Kompan wrote:\n> x"), "OK")
        self.assertEqual(strip_quotes("Jasne\n\nOd: Kompan\nWysłano: niedziela\nTemat: x\n\ntreść"), "Jasne")
        self.assertEqual(strip_quotes("Odpowiedź\n> cytat\n> cytat"), "Odpowiedź")

    def test_answer_below_the_quote(self):
        # The mail looked empty: the text was dropped together with the quote above it
        header = "wt., 15 gru 2026 o 22:39 Kompan <k@gmail.com> napisał(a):"
        self.assertEqual(strip_quotes(f"{header}\n\n> Mam wiersz.\n>\n>\n\n\nFajny wiersz.\n\nCo słychać?\n"),
                         "Fajny wiersz.\n\nCo słychać?")
        self.assertEqual(strip_quotes(f"Hej\n\n{header}\n> Pierwsze?\n\nTak.\n\n> Drugie?\n\nNie.\n-- \nJan"),
                         "Hej\n\nTak.\n\nNie.")
        self.assertEqual(strip_quotes(f"Tak!\n\n{header}\n> x\n> pon., 14 gru 2026 o 10:00 Jan <j@x.pl> "
                                      "napisał(a):\n>> y"), "Tak!")
        html = (f'<div dir="ltr"><br><div class="gmail_quote"><div class="gmail_attr">'
                f'{header.replace("<", "&lt;").replace(">", "&gt;")}<br></div>'
                '<blockquote class="gmail_quote">Mam wiersz.<br></blockquote><div>Fajny wiersz.</div></div></div>')
        read = parse(mail(body=f"{header}\n\n> Mam wiersz.\n\nFajny wiersz.\n"))
        self.assertEqual((read["tresc"], [h["tresc"] for h in read["historia"]]), ("Fajny wiersz.", ["Mam wiersz."]))
        only_html = f"From: Jan <j@x.pl>\nSubject: x\nContent-Type: text/html; charset=utf-8\n\n{html}"
        self.assertEqual(parse(only_html.encode("utf-8"))["tresc"], "Fajny wiersz.")

    def test_answer_under_a_header_without_a_quote(self):
        # Onet (ablelab-plany#154): the answer under "W dniu ... napisał:", no quote at all;
        # it was cut as a quote and the mail came empty
        kompan, _, _ = setup()
        header = "W dniu 2026-12-20 18:05:12 użytkownik Kompan  napisał:"

        def html_only(html, message_id):
            return (f"From: Jurek <jurek@example.com>\nTo: kompan@gmail.com\nSubject: Re: Piątek\n"
                    f"Message-ID: <{message_id}@example.com>\nX-Mailer: onet.poczta\n"
                    f"Content-Type: text/html; charset=utf-8\n\n{html}").encode("utf-8")

        found = kompan.correspondence.receive(html_only(
            f"<div><br></div><div>{header}<br></div><div>Bardzo chętnie, do zobaczenia w piątek.</div>", "onet"))
        self.assertEqual((found["tresc"], found["historia"]), ("Bardzo chętnie, do zobaczenia w piątek.", []))
        found = kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek",
                                                   body=f"{header}\nW piątek pasuje.\n"))
        self.assertEqual((found["tresc"], found["historia"]), ("W piątek pasuje.", []))
        # A quote marked as one, the answer below it: as before
        found = kompan.correspondence.receive(html_only(
            f"<div>{header}</div><blockquote>Wpadniesz w piątek na kawę?</blockquote><div>Wpadnę.</div>", "q"))
        self.assertEqual((found["tresc"], [h["tresc"] for h in found["historia"]]),
                         ("Wpadnę.", ["Wpadniesz w piątek na kawę?"]))
        # Under the header only the user's own letter, not marked: a quote, nothing new
        jurek = kompan.people.find("Jurek")
        kompan.correspondence.sent(jurek, "Kino", "Idziemy w sobotę do kina na ten nowy film?", "<k@x>", "Kino")
        with self.assertLogs("kompan.poczta", "WARNING") as logs:
            found = kompan.correspondence.receive(html_only(
                f"<div>{header}</div><div>Cześć Jurku,</div><div>Idziemy w sobotę do kina na ten nowy film?</div>",
                "kino"))
        self.assertEqual(found["tresc"], "")
        self.assertIn("reason=known_quote", logs.output[0])

    def test_a_short_earlier_message_is_not_a_quote_of_every_answer(self):
        # A short mail or letter ("Tak") is in almost every answer: the answer must not go
        kompan, _, _ = setup()
        header = "W dniu 2026-12-20 18:05:12 użytkownik Kompan  napisał:"

        def html_only(html, message_id):
            return (f"From: Jurek <jurek@example.com>\nTo: kompan@gmail.com\nSubject: Re: Piątek\n"
                    f"Message-ID: <{message_id}@example.com>\nX-Mailer: onet.poczta\n"
                    f"Content-Type: text/html; charset=utf-8\n\n{html}").encode("utf-8")

        kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek", body="Tak\n"))
        kompan.correspondence.sent(kompan.people.find("Jurek"), "Piątek", "Tak", "<t@x>", "Piątek")
        kompan.correspondence.sent(kompan.people.find("Mama"), "Kawa", "Wpadnę do Ciebie w piątek po południu na kawę.",
                                   "<m@x>", "Kawa")
        found = kompan.correspondence.receive(html_only(
            f"<div>{header}</div><div>Tak, do zobaczenia w piątek.</div>", "short"))
        self.assertEqual((found["tresc"], found["historia"]), ("Tak, do zobaczenia w piątek.", []))
        # A letter to someone else is not a quote in Jurek's answer
        found = kompan.correspondence.receive(html_only(
            f"<div>{header}</div><div>Wpadnę do Ciebie w piątek po południu na kawę.</div>", "other"))
        self.assertEqual(found["tresc"], "Wpadnę do Ciebie w piątek po południu na kawę.")
        # The user's short letter alone under the header (after a greeting): a quote
        with self.assertLogs("kompan.poczta", "WARNING"):
            found = kompan.correspondence.receive(html_only(f"<div>{header}</div><div>Cześć,</div><div>Tak</div>",
                                                            "quote"))
        self.assertEqual(found["tresc"], "")

    def test_gmail_quote_without_w_dniu(self):
        # Gmail's own formats: a weekday first, "napisał:" at the end or on the next line
        self.assertEqual(strip_quotes("Dobrze.\n\nczw., 26 lis 2026, 23:37 użytkownik Kompan <k@gmail.com>\n"
                                      "napisał:\n\n> Przyjdziesz?"), "Dobrze.")
        self.assertEqual(strip_quotes("Tak!\n\nsob., 28 lis 2026 o 23:08 Kompan <k@gmail.com> napisał(a):\n"
                                      "\n> Jedziemy?"), "Tak!")
        self.assertEqual(strip_quotes("Tak!\n\nsob.,\xa028 lis 2026 o\xa023:08 Kompan <k@gmail.com> napisał(a):\n"
                                      "Jedziemy?"), "Tak!")
        self.assertEqual(strip_quotes("OK\n\nSat, 28 Nov 2026 at 23:08 Kompan <k@gmail.com> wrote:\n> x"), "OK")
        # a long name wraps the address to the next line, the quote below has no ">"
        self.assertEqual(strip_quotes("Spoko\n\nczw., 26 lis 2026, 23:37 Kompan\n<k@gmail.com> napisał:\nstare\n"
                                      "jeszcze starsze"), "Spoko")
        self.assertEqual(strip_quotes("Dobrze\n\npt., 4 gru 2026 Kompan napisała:\nOK"), "Dobrze")
        self.assertEqual(strip_quotes("W sob., 28 lis 2026 będę w domu."), "W sob., 28 lis 2026 będę w domu.")
        self.assertEqual(strip_quotes("sob., 28 lis 2026 będę w domu."), "sob., 28 lis 2026 będę w domu.")
        html = ('<div dir="ltr">Dobrze.</div><div class="gmail_quote gmail_quote_container">'
                '<div class="gmail_attr">sob., 28 lis 2026 Kompan napisał(a):</div>'
                '<blockquote class="gmail_quote">stare</blockquote></div>')
        self.assertEqual(strip_quotes(html_text(html)), "Dobrze.")

    def test_html_only(self):
        html = ('<html><head><style>p{}</style></head><body><p>Cześć!</p><p>Do jutra.<br>Mama</p>'
                '<div class="gmail_quote">W dniu ... napisał: stare</div></body></html>')
        self.assertEqual(html_text(html).strip(), "Cześć!\n\nDo jutra.\nMama")

    def test_parse(self):
        raw = mail(body="Przyjdziesz?\n\nW dniu niedz. Kompan napisał:\n> stare", attachments=["a.jpg"])
        found = parse(raw)
        self.assertEqual((found["adres"], found["tresc"], found["potwierdzony"]),
                         ("mama@example.com", "Przyjdziesz?", True))
        self.assertEqual(found["zalaczniki"], [{"nazwa": "a.jpg", "typ": "image/jpeg"}])

    def test_sender_check(self):
        def confirmed(auth, sender="mama@example.com"):
            return sender_confirmed(email.message_from_bytes(mail(sender=sender, auth=auth)), sender)

        self.assertTrue(confirmed(GOOD))
        self.assertFalse(confirmed(""))
        self.assertFalse(confirmed("mx.google.com; dkim=fail; spf=softfail; dmarc=fail"))
        self.assertFalse(confirmed("evil.example; dmarc=pass"))  # not Gmail's own header
        self.assertTrue(confirmed("mx.google.com; dkim=pass header.i=@example.com; dmarc=none"))
        self.assertFalse(confirmed("mx.google.com; dkim=pass header.i=@inny.pl; spf=pass smtp.mailfrom=x@inny.pl"))

    def test_parts_fit_the_screen(self):
        text = "\n\n".join(f"Akapit {n}. " + "Bardzo długie zdanie o niczym. " * 12 for n in range(5))
        pieces = parts(text)
        self.assertGreater(len(pieces), 2)
        self.assertTrue(all(mail_lines(piece) <= PART_LINES for piece in pieces))
        self.assertEqual(" ".join(" ".join(pieces).split()), " ".join(text.split()))

    def test_poem_parts_keep_the_verses(self):
        stanza = "\n".join(f"Wers {n} o jesieni, deszczu i liściach za oknem" for n in range(1, 13))
        pieces = parts(f"{stanza}\n\n{stanza}", 7, verses=True)
        self.assertGreater(len(pieces), 2)
        self.assertTrue(all(mail_lines(piece) <= 7 for piece in pieces))
        lines = [line for piece in pieces for line in piece.split("\n") if line]
        self.assertEqual(lines, stanza.split("\n") * 2)  # cut between verses, never inside

    def test_titles(self):
        self.assertEqual(title_of("Re: Odp: Leki", ""), "Leki")
        self.assertEqual(title_of("", "Cześć Radek, jak się masz dzisiaj po wczoraj?"),
                         "Cześć Radek, jak się masz dzisiaj...")
        self.assertEqual(attachments_text([{"typ": "image/jpeg"}] * 2 + [{"typ": "application/pdf"}]),
                         "Są załączniki: 2 zdjęcia i 1 plik, których nie pokażę.")


class CorrespondenceTest(unittest.TestCase):
    def test_every_mail_is_taken(self):
        # A mailbox, not a gate: anyone may write (spam stays in Gmail's Spam folder)
        kompan, _, _ = setup()
        correspondence = kompan.correspondence
        message = correspondence.receive(mail())
        self.assertEqual((message["osoba"], message["stan"], message["temat"], message["z_listy"]),
                         ("Mama", NEW, "Obiad", True))
        self.assertIsNone(correspondence.receive(mail()))  # the same mail again
        stranger = correspondence.receive(mail(sender="jan@example.com", name="Jan Kowalski", subject="Koncert"))
        self.assertEqual((stranger["osoba"], stranger["z_listy"], stranger["stan"]), ("Jan Kowalski", False, NEW))
        # Without a name (or with the address as the name) - not the whole address to read
        bare = correspondence.receive(mail(sender="ktos@Example.com", name="", subject="Pytanie"))
        self.assertEqual((bare["osoba"], bare["email"]), ("Ktoś spoza listy (example.com)", "ktos@example.com"))
        address = correspondence.receive(mail(sender="inny@wp.pl", name="inny@wp.pl", subject="Hej"))
        self.assertEqual(address["osoba"], "Ktoś spoza listy (wp.pl)")
        # Nobody passes for a close person: a taken name gets the address
        fake = correspondence.receive(mail(sender="obcy@example.com", subject="Pilne"))
        self.assertEqual(fake["osoba"], "Mama (obcy@example.com)")
        unconfirmed = correspondence.receive(mail(auth="", subject="Kolacja"))
        self.assertEqual((unconfirmed["osoba"], unconfirmed["z_listy"]), ("Mama (mama@example.com)", False))
        # An auto-reply too: it says why there is no answer yet
        holiday = correspondence.receive(mail(sender="jurek@example.com", subject="Re: Leki",
                                              headers={"Auto-Submitted": "auto-replied"}))
        self.assertEqual((holiday["osoba"], holiday["automat"]), ("Jurek", True))
        self.assertTrue(pages(holiday)[0].startswith("Pisze Jurek, "), pages(holiday)[0])
        self.assertIn("Temat: Leki. To wiadomość automatyczna.", pages(holiday)[0])
        self.assertNotIn("automatyczna", pages(message)[0])
        log = [json.loads(line) for line in (kompan.data / "poczta.jsonl").read_text().splitlines()]
        self.assertEqual(sum(e["rodzaj"] == "mail_przyjety" for e in log), 7)
        self.assertFalse(any(e["rodzaj"] == "mail_odrzucony" for e in log))

    def test_a_reply_to_a_stranger(self):
        kompan, _, mailbox = setup(*letter(("Odpisać?", "Przyjdę na koncert.", ["Jan Kowalski"], "Dzień dobry,")))
        kompan.correspondence.receive(mail(sender="jan@example.com", name="Jan Kowalski", subject="Koncert"))
        kompan.mailbox.start("nowe")
        kompan.mailbox.answer(1)  # Odpowiedz
        session = kompan.session(kompan.mailbox.view()["rozmowa"])
        self.assertTrue(to_confirmation(session)["tekst"].startswith("Do: Jan Kowalski.\n"))
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][:2], ("jan@example.com", "Re: Koncert"))

    def test_a_reply_to_a_sent_message_joins_its_topic(self):
        kompan, _, mailbox = setup(*letter(("Przekazać?", "Radek dostaje leki za późno.", ["Mama"], "", "Leki"),
                                           title="Leki"))
        session = kompan.letters.start({"people": ["Mama"], "topic": QUESTION})
        to_confirmation(session, YES, YES)  # Do: Mama, Sprawa: Pytanie
        choose(session, SEND)
        sent_id = mailbox.headers[0]["Message-ID"]
        [ours] = kompan.correspondence.topics("Mama")
        self.assertEqual(ours["temat"], "Leki")
        reply = kompan.correspondence.receive(mail(subject="Re: Leki",
                                                   body="Zadzwonię do przychodni.", reply_to=sent_id))
        self.assertEqual((reply["temat_id"], reply["temat"]), (ours["temat_id"], "Leki"))
        messages = kompan.correspondence.topic(ours["temat_id"])
        self.assertEqual([m["kierunek"] for m in messages], [FROM, TO])  # the newest first
        # Replying is normal, nothing about it under the message
        self.assertTrue(mailbox.mails[0][2].endswith("mogą zdarzyć się nieścisłości.\n"), mailbox.mails[0][2])

    def test_a_reply_reminds_what_the_user_wrote(self):
        kompan, _, _ = setup()
        mama = {"imie": "Mama", "email": "mama@example.com"}
        ours = kompan.correspondence.sent(mama, "Sobota", "Przyjedziesz w sobotę? Upiekę ciasto.",
                                          "<ours@kompan>", "Sobota")
        ours = kompan.correspondence.update(ours["id"], czas="2026-11-23T10:00:00+00:00")
        reply = kompan.correspondence.receive(mail(subject="Re: Sobota", body="Tak, będę o 12.",
                                                   reply_to="<ours@kompan>"))
        self.assertEqual(reply["odpowiedz_na"]["tresc"], "Przyjedziesz w sobotę? Upiekę ciasto.")
        first = pages(reply)[0]
        self.assertIn("Temat: Sobota. To odpowiedź na Twoją wiadomość z 23.11: "
                      "„Przyjedziesz w sobotę? Upiekę ciasto.”\n\nTak, będę o 12.", first)
        # A reply to a reply from the person: nothing to remind
        again = kompan.correspondence.receive(mail(subject="Re: Sobota", body="I jeszcze coś.",
                                                   reply_to=reply["message_id"]))
        self.assertNotIn("odpowiedz_na", again)
        self.assertNotIn("To odpowiedź", pages(again)[0])
        # A mail that is not a reply: as before
        self.assertNotIn("To odpowiedź", pages(kompan.correspondence.receive(mail(subject="Inne")))[0])

    def test_a_long_message_is_reminded_by_its_first_sentence(self):
        day = "2026-11-23T10:00:00+00:00"
        self.assertEqual(reminder({"czas": day, "tresc": "Jedno. Dwa? Trzy!"}),
                         " To odpowiedź na Twoją wiadomość z 23.11: „Jedno.”")
        long = reminder({"czas": day, "tresc": "słowo " * 80})
        self.assertTrue(long.endswith("...”"), long)
        self.assertLessEqual(mail_lines(long.split("„")[1].rstrip("”")), 3)
        self.assertIn("(link)", reminder({"czas": day, "tresc": "Zobacz https://example.com/x"}))

    def test_a_long_mail_uses_the_whole_width_of_the_screen(self):
        kompan, _, _ = setup()
        body = "\n\n".join(("Zdanie o pogodzie i o tym, co u nas słychać w domu. " * 4).strip() for _ in range(6))
        screens = pages(kompan.correspondence.receive(mail(body=body)))
        self.assertEqual(len(screens), 3)  # 1250 characters; with game-width lines it took 6 screens
        self.assertTrue(all(mail_lines(s) <= 10 for s in screens), [mail_lines(s) for s in screens])
        self.assertIn("To dłuższa wiadomość, 3 części.", screens[0])

    def test_the_reminder_does_not_push_the_reply_off_the_screen(self):
        kompan, _, _ = setup()
        mama = {"imie": "Mama", "email": "mama@example.com"}
        kompan.correspondence.sent(mama, "Sobota", "Przyjedziesz? " + "Bardzo długie zdanie " * 12,
                                   "<ours@kompan>", "Sobota")
        reply = kompan.correspondence.receive(mail(subject="Re: Sobota", body="Odpowiedź " * 70,
                                                   reply_to="<ours@kompan>"))
        screens = pages(reply)
        self.assertTrue(all(mail_lines(s) <= 10 for s in screens), [mail_lines(s) for s in screens])
        self.assertIn("To odpowiedź na Twoją wiadomość", screens[0])

    def test_postponed_news(self):
        self.assertEqual(postponed_news(["Mama", "Jurek"], 3),
                         "Czekają na Ciebie wiadomości od: Mama, Jurek. Przeczytać?")

    def test_announcements_once_and_at_the_start(self):
        kompan, _, _ = setup()
        kompan.correspondence.receive(mail())
        self.assertEqual(kompan.correspondence.announcements(False),
                         ["Masz nową wiadomość. Pisze Mama. Przeczytasz ją w Kompanie."])
        self.assertEqual(kompan.correspondence.announcements(False), [])
        self.assertEqual(kompan.correspondence.announcements(True), ["W Kompanie czekają wiadomości od: Mama."])

    def test_checker(self):
        kompan, _, _ = setup()
        recorded = []
        checker = Checker(lambda handle: handle(mail()), kompan.correspondence, recorded.append)
        checker.check()
        self.assertEqual(len(recorded), 1)

        def broken(handle):
            raise OSError("brak sieci")

        Checker(broken, kompan.correspondence).check()
        self.assertIn("poczta_blad", (kompan.data / "poczta.jsonl").read_text())

    def test_checker_state(self):
        """For the alarm (ablelab-plany #105): the last check that worked, failures since then."""
        kompan, _, _ = setup()
        works = [True]

        def fetch(handle):
            if not works[0]:
                raise OSError("brak sieci: imap.example.com")

        checker = Checker(fetch, kompan.correspondence)
        self.assertEqual((checker.checked_at, checker.error), (None, None))
        checker.check()
        checked = checker.checked_at
        self.assertTrue(checked)
        works[0] = False
        checker.check()
        first = dict(checker.error)
        self.assertEqual(set(first), {"since", "at", "kind"})
        self.assertEqual(first["kind"], "OSError")  # not the message
        checker.error["since"] = "2026-01-01T00:00:00+00:00"
        checker.check()
        self.assertEqual(checker.error["since"], "2026-01-01T00:00:00+00:00")  # since the first failure
        self.assertEqual(checker.checked_at, checked)
        works[0] = True
        checker.check()
        self.assertIsNone(checker.error)


class FakeGmail:
    """An IMAP inbox: {uid: raw}, UIDNEXT, UIDVALIDITY; remembers every call."""

    def __init__(self, mails=None, validity=7):
        self.mails = dict(mails or {})
        self.validity = validity
        self.calls = []
        self.flags_changed = False

    def add(self, raw):
        self.mails[max(self.mails, default=0) + 1] = raw

    def __call__(self, host, port, timeout):
        self.calls.append(("connect", host, port))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def status(self, box, what):
        following = max(self.mails, default=0) + 1
        return "OK", [f'"{box}" (UIDNEXT {following} UIDVALIDITY {self.validity})'.encode()]

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))

    def uid(self, command, *args):
        self.calls.append(("uid", command, *args))
        if command == "SEARCH":
            low = int(args[1].split()[1].split(":")[0])
            found = [u for u in sorted(self.mails) if u >= low] or [max(self.mails)]  # like Gmail: N:* never empty
            return "OK", [" ".join(map(str, found)).encode()]
        if command == "FETCH":
            assert args[1] == "(BODY.PEEK[])"
            uid = int(args[0])
            return "OK", [(f"{uid} (UID {uid} BODY[] {{3}}".encode(), self.mails[uid]), b")"]
        raise AssertionError(command)

    def store(self, *args):
        self.flags_changed = True

    def search(self, *args):
        raise AssertionError("no UNSEEN search - old mail is never taken")


ABLELAB = "ablelab.contact@gmail.com"
ABLELAB_OK = ("mx.google.com; dkim=pass header.i=@gmail.com; spf=pass smtp.mailfrom=ablelab.contact@gmail.com; "
              "dmarc=pass")


def ad_mail(sender=ABLELAB, auth=ABLELAB_OK, reply_to='"Anna Nowak" <anna@example.org>', ad="muzyka",
            body="Gram na gitarze i chętnie spróbuję.", subject="Odpowiedź na ogłoszenie: Szukam kogoś do muzyki"):
    """A reply to an ad as the server sends it (wicero functions/ads_api.py)."""
    headers = {}
    if reply_to:
        headers["Reply-To"] = reply_to
    if ad:
        headers["X-AbleLab-Ad"] = ad
    return mail(sender=sender, name="AbleLab", subject=subject, body=body, auth=auth, headers=headers,
                message_id=f"<{abs(hash((sender, reply_to, ad, auth, body)))}@ablelab>")


class AdReplyTest(unittest.TestCase):
    """A reply to the user's ad comes from the AbleLab mailbox with the person
    in Reply-To (ablelab-plany watki/ogloszenia.md): shown as that person."""

    def test_the_real_reply(self):
        found = parse(ad_mail())
        self.assertEqual((found["adres"], found["nazwa"], found["ogloszenie"], found["potwierdzony"]),
                         ("anna@example.org", "Anna Nowak", "muzyka", False))
        kompan, _, _ = setup()
        message = kompan.correspondence.receive(ad_mail())
        self.assertEqual((message["osoba"], message["email"], message["z_listy"], message["nowa_osoba"],
                          message["ogloszenie"], message["temat"]),
                         ("Anna Nowak", "anna@example.org", False, True, "muzyka", AD_TOPIC))
        self.assertIn("Pisze Anna Nowak, ", pages(message)[0])
        self.assertIn("Temat: Odpowiedź na Twoje ogłoszenie. To nowa osoba, nie ma jej na Twojej liście.",
                      pages(message)[0])
        self.assertEqual(entry_news(kompan.correspondence, [message]),
                         "Masz nową wiadomość. Pisze Anna Nowak, odpowiedź na Twoje ogłoszenie.")
        self.assertEqual(kompan.correspondence.announcements(False),
                         ["Masz nową wiadomość. Pisze Anna Nowak, odpowiedź na Twoje ogłoszenie. "
                          "Przeczytasz ją w Kompanie."])
        # Not added to the list
        self.assertIsNone(kompan.people.by_address("anna@example.org"))
        log = [json.loads(line) for line in (kompan.data / "poczta.jsonl").read_text().splitlines()]
        self.assertEqual(log[-1]["ogloszenie"], "muzyka")

    def test_reply_goes_to_the_person(self):
        kompan, _, mailbox = setup(*letter(("Odpisać?", "Zapraszam na próbę.", ["Anna Nowak"], "Dzień dobry,")))
        kompan.correspondence.receive(ad_mail())
        kompan.mailbox.start("nowe")
        kompan.mailbox.answer(1)  # Odpowiedz
        session = kompan.session(kompan.mailbox.view()["rozmowa"])
        self.assertTrue(to_confirmation(session)["tekst"].startswith("Do: Anna Nowak.\n"))
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][0], "anna@example.org")

    def test_forged_and_incomplete_mails_stay_as_they_were(self):
        kompan, _, _ = setup()
        receive = kompan.correspondence.receive
        cases = {
            "not confirmed by Gmail": ad_mail(auth=""),
            "a fake result below": ad_mail(auth="evil.example; dkim=pass header.i=@gmail.com; dmarc=pass"),
            "without Reply-To": ad_mail(reply_to=""),
            "without the ad header": ad_mail(ad=""),
            "a bad ad id": ad_mail(ad="../x y"),
            "two addresses in Reply-To": ad_mail(reply_to="anna@example.org, ola@example.org"),
            "Reply-To is the mailbox itself": ad_mail(reply_to=ABLELAB),
        }
        for what, raw in cases.items():
            message = receive(raw)
            self.assertEqual((message["email"], message.get("ogloszenie"), message.get("nowa_osoba")),
                             (ABLELAB, None, None), what)
            self.assertEqual(message["osoba"], "AbleLab", what)
        # Another sender with the header and Reply-To: an ordinary mail from that sender
        other = receive(ad_mail(sender="obcy@example.com",
                                auth=GOOD.replace("mama@example.com", "obcy@example.com")))
        self.assertEqual((other["email"], other.get("ogloszenie")), ("obcy@example.com", None))

    def test_nobody_passes_for_a_close_person(self):
        kompan, _, _ = setup()
        message = kompan.correspondence.receive(ad_mail(reply_to="Mama <mama@example.com>"))
        self.assertEqual((message["osoba"], message["z_listy"], message["nowa_osoba"]),
                         ("Mama (mama@example.com)", False, False))
        unnamed = kompan.correspondence.receive(ad_mail(reply_to="ola@example.org", body="Inna"))
        self.assertEqual(unnamed["osoba"], "Ktoś spoza listy (example.org)")

    def test_the_mailbox_from_the_environment(self):
        with mock.patch.dict("os.environ", {"AP_KOMPAN_OGLOSZENIA": "Inna@Example.com"}):
            self.assertIsNone(parse(ad_mail())["ogloszenie"])
            auth = "mx.google.com; dkim=pass header.i=@example.com; dmarc=pass"
            self.assertEqual(parse(ad_mail(sender="inna@example.com", auth=auth))["adres"], "anna@example.org")


class ThreadTest(unittest.TestCase):
    """ablelab-plany #89, stage 1: the history from the quotes and one topic for one thread."""

    GMAIL = ("Jadę!\n\nW dniu sob., 12 gru 2026 o 10:05 Tomek Nowak <tomek@example.com> napisał(a):\n"
             "> To jedźmy w sobotę o 9.\n>\n"
             "> W dniu pt., 11 gru 2026 o 20:00 Ania <ania@example.com> napisał(a):\n"
             ">> Może wyjazd?\n>> -- \n>> Ania\n")
    OUTLOOK = ("Tak.\n\n________________________________\nOd: Tomek Nowak <tomek@example.com>\n"
               "Wysłano: sobota, 12 grudnia 2026 10:05\nDo: Ania\nTemat: Re: wyjazd\n\nTo jedźmy.\n\n"
               "-----Original Message-----\nFrom: Ania\nSent: Friday, December 11, 2026 8:00 PM\n"
               "Subject: wyjazd\n\nMoże wyjazd?\n")

    def test_history_from_gmail_quotes(self):
        self.assertEqual(quote_history(self.GMAIL), [
            {"kto": "Ania", "adres": "ania@example.com", "kiedy": "2026-12-11T20:00", "tresc": "Może wyjazd?"},
            {"kto": "Tomek Nowak", "adres": "tomek@example.com", "kiedy": "2026-12-12T10:05",
             "tresc": "To jedźmy w sobotę o 9."}])

    def test_history_from_outlook_blocks(self):
        self.assertEqual(quote_history(self.OUTLOOK), [
            {"kto": "Ania", "adres": None, "kiedy": "2026-12-11T20:00", "tresc": "Może wyjazd?"},
            {"kto": "Tomek Nowak", "adres": "tomek@example.com", "kiedy": "2026-12-12T10:05", "tresc": "To jedźmy."}])

    def test_history_without_a_name_and_without_quotes(self):
        self.assertEqual(quote_history("Przyjdziesz?\n\nW dniu niedz. Kompan napisał:\n> stare"),
                         [{"kto": None, "adres": None, "kiedy": None, "tresc": "stare"}])
        self.assertEqual(quote_history("Thu, Nov 26, 2026 at 11:37 PM"), [])
        self.assertEqual(quote_history("Tylko tyle.\n-- \nJan"), [])
        self.assertEqual(quote_history("OK\n\nOn Sun, Nov 15, 2026 at 6:40 PM John <j@example.com> wrote:\n> x")[0]
                         ["kiedy"], "2026-11-15T18:40")

    def test_history_from_html(self):
        html = ('<div dir="ltr">Jadę!</div><div class="gmail_quote">'
                '<div class="gmail_attr">W dniu sob., 12 gru 2026 o 10:05 Tomek &lt;tomek@example.com&gt; '
                'napisał(a):</div><blockquote class="gmail_quote">To jedźmy\nw sobotę.<br>'
                '<div class="gmail_quote"><div class="gmail_attr">W dniu pt., 11 gru 2026 o 20:00 Ania '
                '&lt;ania@example.com&gt; napisał(a):</div><blockquote>Może wyjazd?</blockquote></div>'
                '</blockquote></div>')
        self.assertEqual(html_text(html).strip(), "Jadę!")  # reading the mail: as before
        self.assertEqual([(h["kto"], h["tresc"]) for h in quote_history(html_text(html, quotes=True))],
                         [("Ania", "Może wyjazd?"), ("Tomek", "To jedźmy w sobotę.")])

    def test_history_and_references_are_kept(self):
        kompan, _, _ = setup()
        message = kompan.correspondence.receive(mail(
            sender="tomek@example.com", name="Tomek", subject="Re: wyjazd", body=self.GMAIL,
            headers={"In-Reply-To": "<b@example.com>", "References": "<a@example.com> <b@example.com>"}))
        self.assertEqual(message["odnosniki"], ["<b@example.com>", "<a@example.com>"])
        self.assertEqual(message["tresc"], "Jadę!")
        self.assertEqual([h["kto"] for h in message["historia"]], ["Ania", "Tomek Nowak"])

    def test_answers_to_a_mail_kompan_never_got_are_one_topic(self):
        kompan, _, _ = setup()
        root = {"In-Reply-To": "<root@example.com>", "References": "<root@example.com>"}
        first = kompan.correspondence.receive(mail(sender="tomek@example.com", name="Tomek",
                                                   subject="Re: wyjazd", body="Jadę.", headers=root))
        second = kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek",
                                                    subject="Re: wyjazd", body="Ja też.", headers=root))
        self.assertEqual(second["temat_id"], first["temat_id"])
        other = kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek", subject="Re: wyjazd",
                                                   body="Inny.", headers={"References": "<inny@example.com>"}))
        self.assertNotEqual(other["temat_id"], first["temat_id"])  # other references: not by the subject

    def test_without_headers_by_the_reply_subject(self):
        kompan, _, _ = setup()
        first = kompan.correspondence.receive(mail(subject="Wyjazd w sobotę", body="Jedziemy?",
                                                   headers={"Cc": "Jurek <jurek@example.com>"}))
        reply = kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek",
                                                   subject="Odp: Wyjazd w sobotę", body="Tak."))
        self.assertEqual(reply["temat_id"], first["temat_id"])
        # Without "Re:", with a general subject or nobody in common - a new topic
        for sender, subject in (("jurek@example.com", "Wyjazd w sobotę"), ("jurek@example.com", "Re: Pytanie"),
                                ("obcy@example.com", "Re: Wyjazd w sobotę")):
            other = kompan.correspondence.receive(mail(sender=sender, name="X", subject=subject, body=subject))
            self.assertNotEqual(other["temat_id"], first["temat_id"], subject)

    def test_an_old_topic_is_not_joined_by_the_subject(self):
        kompan, _, _ = setup()
        first = kompan.correspondence.receive(mail(subject="Wyjazd w sobotę", body="Jedziemy?"))
        kompan.correspondence.update(first["id"], czas="2026-01-01T10:00:00+00:00")
        reply = kompan.correspondence.receive(mail(subject="Re: Wyjazd w sobotę", body="Tak."))
        self.assertNotEqual(reply["temat_id"], first["temat_id"])


class GroupTest(unittest.TestCase):
    """ablelab-plany #89, stage 2: a conversation of many people - one entry, one
    announcement, read in order with names, with what came before the user was added."""

    ROOT = {"In-Reply-To": "<root@example.com>", "References": "<root@example.com>"}
    QUOTE = "\n\nW dniu pt., 11 gru 2026 o 20:00 Ania <ania@example.com> napisał(a):\n> Może wyjazd w sobotę?\n"

    def thread(self):
        """Tomek answers Ania's mail (never sent to Kompan), Mama answers Tomek."""
        kompan, client, mailbox = setup()
        correspondence = kompan.correspondence
        tomek = correspondence.receive(mail(
            sender="tomek@example.com", name="Tomek", subject="Re: wyjazd", auth="", body="Jadę!" + self.QUOTE,
            message_id="<t1@example.com>", headers={"Cc": "Ania <ania@example.com>", **self.ROOT}))
        mama = correspondence.receive(mail(
            subject="Re: wyjazd", body="Ja też.", message_id="<m1@example.com>",
            headers={"Cc": "Tomek <tomek@example.com>, Ania <ania@example.com>",
                     "In-Reply-To": "<t1@example.com>", "References": "<root@example.com> <t1@example.com>"}))
        return kompan, tomek, mama

    def read_all(self, view, box):
        seen = [view["tekst"]]
        while view["opcje"] == [NEXT]:
            view = box.answer(1)
            seen.append(view["tekst"])
        return "\n".join(seen), view

    def test_names(self):
        self.assertEqual([names_and(n) for n in (["A"], ["A", "B"], ["A", "B", "C"], ["A", "B", "C", "D"])],
                         ["A", "A i B", "A, B i C", "A, B i 2 inne osoby"])

    def test_one_entry_in_the_list(self):
        kompan, tomek, _ = self.thread()
        self.assertEqual(kompan.correspondence.group(tomek["temat_id"]), ["Tomek", "Mama", "Ania"])
        entries = kompan.correspondence.people_list()
        self.assertEqual([(e["osoba"], e["nowe"]) for e in entries], [("Tomek, Mama i Ania", 2)])
        self.assertEqual(kompan.correspondence.topics("Mama"), [])  # not repeated at each person

    def test_one_announcement(self):
        kompan, tomek, _ = self.thread()
        correspondence = kompan.correspondence
        self.assertEqual(correspondence.announcements(False), [
            f"Rozmowa: {tomek['temat']}. Piszą: Tomek, Mama i Ania. Nowe wiadomości: 2. Przeczytasz ją w Kompanie."])
        self.assertEqual(correspondence.announcements(False), [])
        # Another one while the conversation is not read: no second announcement
        correspondence.receive(mail(sender="jurek@example.com", name="Jurek", subject="Re: wyjazd", body="I ja.",
                                    auth=GOOD.replace("mama", "jurek"),
                                    headers={"In-Reply-To": "<m1@example.com>", "References": "<root@example.com>"}))
        self.assertEqual(correspondence.announcements(False), [])
        self.assertEqual(entry_news(correspondence, correspondence.new()),
                         f"Rozmowa: {tomek['temat']}. Piszą: Tomek, Mama i 2 inne osoby. Nowe wiadomości: 3.")

    def test_read_in_order_with_the_history(self):
        kompan, tomek, mama = self.thread()
        box = kompan.mailbox
        view = box.start("nowe")
        self.assertTrue(view["tekst"].startswith(
            f"Rozmowa: {tomek['temat']}. Piszą: Tomek, Mama i Ania. Zanim Cię dołączono:\n\n"
            "Ania, 11.12, 20:00: Może wyjazd w sobotę?"), view["tekst"])
        text, view = self.read_all(view, box)
        self.assertRegex(text, r"(?s)Pisze Tomek, [\d.:, ]+\.\n\nJadę!.*Pisze Mama, [\d.:, ]+\.\n\nJa też\.")
        self.assertNotIn("Temat:", text)
        self.assertEqual(view["opcje"], [REPLY, AGAIN, LATER, NO_REPLY])
        view = box.answer(3)  # Później - both messages were one item
        self.assertEqual((view["status"], view["tekst"]), (KONIEC, ALL_READ))
        self.assertEqual({m["stan"] for m in kompan.correspondence.received()}, {WAITING})

    def test_no_reply_closes_the_conversation(self):
        kompan, _, _ = self.thread()
        box = kompan.mailbox
        _, view = self.read_all(box.start("nowe"), box)
        view = box.answer(4)  # Nie odpowiadam
        self.assertEqual(view["tekst"], "Dobrze. Gdyby jednak trzeba było odpowiedzieć, znajdziesz ją w "
                                        "Wiadomościach, u: Tomek, Mama i Ania.")
        self.assertEqual({m["stan"] for m in kompan.correspondence.received()}, {CLOSED})

    def test_from_the_list(self):
        kompan, _, _ = self.thread()
        box = kompan.mailbox
        box.start("lista")
        view = box.answer(2)  # Tomek, Mama i Ania (nowa)
        self.assertIn("Zanim Cię dołączono:", view["tekst"])
        _, view = self.read_all(view, box)
        self.assertEqual(view["opcje"], [WRITE, AGAIN, ENOUGH])
        self.assertEqual(box.back()["opcje"][1], "Tomek, Mama i Ania (nowa)")  # waits for an answer

    def test_reply_goes_to_everybody_in_it(self):
        kompan, tomek, mama = self.thread()
        context = kompan.reply_context(mama)
        self.assertTrue(context["grupa"])
        self.assertEqual((context["osoba"], [o["imie"] for o in context["inni"]]), ("Mama", ["Tomek", "Ania"]))
        opening = kompan.reply_opening(mama, context)
        self.assertIn("Cała rozmowa po kolei", opening)
        self.assertLess(opening.index("Może wyjazd"), opening.index("Jadę!"))
        self.assertLess(opening.index("Jadę!"), opening.index("Ja też."))

    def test_known_history_is_not_shown_again(self):
        kompan, _, _ = setup()
        correspondence = kompan.correspondence
        root = correspondence.receive(mail(subject="Wyjazd", body="Może wyjazd w sobotę?",
                                           message_id="<root@example.com>"))
        answer = correspondence.receive(mail(
            sender="tomek@example.com", name="Tomek", subject="Re: Wyjazd", auth="",
            body="Jadę!\n\nW dniu niedz., 15 lis 2026 o 18:40 Mama <mama@example.com> napisał(a):\n"
                 "> Może wyjazd w sobotę?\n", headers=self.ROOT))
        self.assertEqual(answer["temat_id"], root["temat_id"])
        self.assertEqual(correspondence.group(root["temat_id"]), ["Mama", "Tomek"])
        self.assertEqual(correspondence.missing_history(root["temat_id"]), [])
        view = kompan.mailbox.start("nowe")
        self.assertTrue(view["tekst"].startswith("Rozmowa: Wyjazd. Piszą: Mama i Tomek. Pisze Mama"), view["tekst"])

    def test_read_from_a_conversation_with_kompan(self):
        """"Przeczytać teraz?" in a conversation: the whole conversation of many people."""
        kompan, _, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"),
                             said("A co jutro?", "Nic", "Spacer", mail=True))
        correspondence = kompan.correspondence
        tomek = correspondence.receive(mail(
            sender="tomek@example.com", name="Tomek", subject="Re: wyjazd", auth="", body="Jadę!" + self.QUOTE,
            message_id="<t1@example.com>", headers=self.ROOT))
        correspondence.receive(mail(subject="Re: wyjazd", body="Ja też.", headers={
            "In-Reply-To": "<t1@example.com>", "References": "<root@example.com> <t1@example.com>"}))
        conversation = kompan.new()
        conversation.answer(1)
        conversation.answer(1)  # Tak
        view = conversation.view()
        self.assertIn("Zanim Cię dołączono:", view["tekst"])
        seen = [view["tekst"]]
        while texts(view["opcje"]) == [NEXT]:
            conversation.answer(1)
            view = conversation.view()
            seen.append(view["tekst"])
        self.assertIn("Ja też.", "\n".join(seen))
        conversation.answer(texts(view["opcje"]).index(NO_REPLY) + 1)
        self.assertEqual({m["stan"] for m in correspondence.thread(tomek["temat_id"])}, {CLOSED})

    def test_a_quote_without_an_address_by_the_name_from_the_header(self):
        """Outlook quotes "Od: Anna Kowalska" - the same person as "Mama" on the list."""
        kompan, _, _ = setup()
        correspondence = kompan.correspondence
        first = correspondence.receive(mail(name="Anna Kowalska", subject="Obiad", body="Przyjdziesz?",
                                            message_id="<o1@example.com>"))
        second = correspondence.receive(mail(
            name="Anna Kowalska", subject="Re: Obiad", message_id="<o2@example.com>",
            body="Czekam na odpowiedź.\n\n________________________________\nOd: Anna Kowalska\n"
                 "Wysłano: niedziela, 15 listopada 2026 17:40\nTemat: Obiad\n\nPrzyjdziesz?\n",
            headers={"In-Reply-To": "<o1@example.com>", "References": "<o1@example.com>"}))
        self.assertEqual(second["temat_id"], first["temat_id"])
        self.assertEqual(correspondence.group(first["temat_id"]), [])
        self.assertEqual([e["osoba"] for e in correspondence.people_list()], ["Mama"])
        self.assertEqual(correspondence.missing_history(first["temat_id"]), [])

    def test_quotes_alone_do_not_make_a_conversation_of_many(self):
        """One writer, nobody in To / Cc: the user under another name, the
        writer's second address or a forwarded mail in the quote change nothing."""
        for sender in ("Radosław Kowalski", "Kompan", "Mama <druga@example.com>", "Biuro <biuro@example.com>"):
            kompan, _, _ = setup()
            message = kompan.correspondence.receive(mail(
                subject="Re: Obiad", body=f"Tak.\n\n________________________________\nOd: {sender}\n"
                "Wysłano: niedziela, 15 listopada 2026 18:40\nTemat: Obiad\n\nBędziesz?\n"))
            self.assertEqual(kompan.correspondence.group(message["temat_id"]), [], sender)
            self.assertEqual([e["osoba"] for e in kompan.correspondence.people_list()], ["Mama"], sender)

    def test_one_person_to_many_stays_as_it_was(self):
        kompan, _, _ = setup()
        message = kompan.correspondence.receive(mail(headers=CC))
        self.assertEqual(kompan.correspondence.group(message["temat_id"]), [])
        self.assertEqual(kompan.correspondence.announcements(False),
                         ["Masz nową wiadomość. Pisze Mama. Przeczytasz ją w Kompanie."])


class InboxTest(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp()) / "poczta_stan.json"

    def check(self, gmail):
        handled = []
        with mock.patch("kompan.poczta.imaplib.IMAP4_SSL", gmail):
            Inbox("kompan@gmail.com", "haslo", self.state)(handled.append)
        return handled

    def test_an_old_mailbox_gives_nothing_old(self):
        gmail = FakeGmail({n: b"stary%d" % n for n in range(1, 501)})  # years of mail, read or not
        self.assertEqual(self.check(gmail), [])
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual((saved["uidvalidity"], saved["ostatni_uid"]), (7, 500))
        self.assertEqual(self.check(gmail), [])  # still nothing - the inbox is not even opened
        self.assertNotIn("select", [c[0] for c in gmail.calls])
        gmail.add(b"nowy1")
        gmail.add(b"nowy2")
        self.assertEqual(self.check(gmail), [b"nowy1", b"nowy2"])
        self.assertEqual(self.check(gmail), [])  # each one once
        self.assertIn(("select", "INBOX", True), gmail.calls)  # read-only
        self.assertFalse(gmail.flags_changed)  # Gmail's read / unread untouched

    def test_at_most_a_few_at_a_time(self):
        gmail = FakeGmail({1: b"a"})
        self.check(gmail)
        for n in range(MAX_PER_CHECK + 5):
            gmail.add(b"m%d" % n)
        first = self.check(gmail)
        self.assertEqual(len(first), MAX_PER_CHECK)
        self.assertEqual(first + self.check(gmail), [b"m%d" % n for n in range(MAX_PER_CHECK + 5)])

    def test_a_failure_leaves_the_rest(self):
        gmail = FakeGmail({1: b"a"})
        self.check(gmail)
        gmail.add(b"dobry")
        gmail.add(b"zly")
        gmail.add(b"potem")

        def handle(raw):
            if raw == b"zly":
                raise OSError("brak sieci")
            handled.append(raw)

        handled = []
        with mock.patch("kompan.poczta.imaplib.IMAP4_SSL", gmail), self.assertRaises(OSError):
            Inbox("kompan@gmail.com", "haslo", self.state)(handle)
        self.assertEqual(handled, [b"dobry"])
        self.assertEqual(self.check(gmail), [b"zly", b"potem"])  # tried again, nothing skipped

    def test_another_mailbox_starts_again(self):
        gmail = FakeGmail({1: b"a"})
        self.check(gmail)
        other = FakeGmail({n: b"inny%d" % n for n in range(1, 40)}, validity=99)
        self.assertEqual(self.check(other), [])  # its old mail neither
        other.add(b"nowy")
        self.assertEqual(self.check(other), [b"nowy"])

    def test_an_empty_mailbox(self):
        gmail = FakeGmail()
        self.assertEqual(self.check(gmail), [])
        gmail.add(b"pierwszy")
        self.assertEqual(self.check(gmail), [b"pierwszy"])


    def test_no_reply_addresses(self):
        for address in ("no-reply@accounts.google.com", "googlealerts-noreply@google.com",
                        "Do_Not_Reply@bank.pl", "donotreply@example.com", "MAILER-DAEMON@googlemail.com",
                        "postmaster@wp.pl", "no.reply@example.com"):
            self.assertTrue(no_reply(address), address)
        for address in ("mama@example.com", "noemi@example.com", "reply@example.com", ""):
            self.assertFalse(no_reply(address), address)
        kompan, _, _ = setup()
        alert = kompan.correspondence.receive(mail(sender="no-reply@accounts.google.com", name="Google",
                                                   subject="Alert bezpieczeństwa", auth=""))
        self.assertEqual((alert["automat"], alert["bez_odpowiedzi"]), (True, True))
        self.assertIn("Temat: Alert bezpieczeństwa. To wiadomość automatyczna, nie da się na nią odpowiedzieć.",
                      pages(alert)[0])
        # A newsletter from a normal address: marked, but a reply is possible
        news = kompan.correspondence.receive(mail(sender="sklep@example.com", name="Sklep", subject="Promocja",
                                                  headers={"List-Unsubscribe": "<mailto:x@example.com>"}))
        self.assertEqual((news["automat"], news["bez_odpowiedzi"]), (True, False))
        self.assertNotIn("nie da się", pages(news)[0])


class MailboxTest(unittest.TestCase):
    def test_no_reply_without_odpowiedz(self):
        kompan, _, _ = setup()
        kompan.correspondence.receive(mail(sender="googlealerts-noreply@google.com", name="Google Alerts",
                                           subject="Alert", auth=""))
        box = kompan.mailbox
        view = box.start("nowe")
        self.assertIn("nie da się na nią odpowiedzieć", view["tekst"])
        self.assertEqual(view["opcje"], [AGAIN, LATER, NO_REPLY])
        view = box.start("lista")
        view = box.answer(2)  # Google Alerts - one topic, straight to it
        self.assertEqual(view["opcje"], [AGAIN, ENOUGH])

    def test_new_ones_one_after_another(self):
        kompan, _, _ = setup()
        kompan.correspondence.receive(mail())
        kompan.correspondence.receive(mail(sender="jurek@example.com", subject="Mecz", body="Oglądasz?",
                                           auth=GOOD.replace("mama", "jurek")))
        box = kompan.mailbox
        view = box.start("nowe")
        self.assertEqual(view["status"], POCZTA)
        self.assertRegex(view["tekst"], r"^Pisze Mama, \d\d\.\d\d, \d\d:\d\d\. Temat: Obiad\.\n\nPrzyjdziesz")
        self.assertEqual(view["opcje"], [REPLY, AGAIN, LATER, NO_REPLY])
        view = box.answer(3)  # Później - the next one
        self.assertTrue(view["tekst"].startswith("Pisze Jurek"))
        view = box.answer(4)  # Nie odpowiadam
        self.assertEqual((view["tekst"], view["opcje"]),
                         ("Dobrze. Gdyby jednak trzeba było odpowiedzieć, znajdziesz ją w Wiadomościach, u: Jurek.", [NEXT]))
        view = box.answer(1)
        self.assertEqual((view["status"], view["tekst"]), (KONIEC, ALL_READ))
        states = {m["osoba"]: m["stan"] for m in kompan.correspondence._all()}
        self.assertEqual(states, {"Mama": WAITING, "Jurek": CLOSED})
        # Nothing is lost: Jurek is still in the list
        view = box.start("lista")
        self.assertEqual(view["opcje"], [LETTER_BUTTON, "Mama (nowa)", "Jurek", ENOUGH])

    def test_long_message_in_parts(self):
        kompan, _, _ = setup()
        kompan.correspondence.receive(mail(body="\n\n".join("Zdanie o pogodzie. " * 15 for _ in range(4))))
        view = kompan.mailbox.start("nowe")
        self.assertIn("To dłuższa wiadomość,", view["tekst"])
        self.assertEqual(view["opcje"], [NEXT])
        while view["opcje"] == [NEXT]:
            view = kompan.mailbox.answer(1)
        self.assertEqual(view["opcje"], [REPLY, AGAIN, LATER, NO_REPLY])
        view = kompan.mailbox.answer(2)  # Przeczytaj jeszcze raz
        self.assertIn("To dłuższa wiadomość,", view["tekst"])

    def test_browsing_person_topics_messages(self):
        kompan, _, _ = setup()
        first = kompan.correspondence.receive(mail(body="Pierwsza."))
        kompan.correspondence.receive(mail(subject="Re: Obiad", body="Druga.", reply_to=first["message_id"]))
        kompan.correspondence.receive(mail(subject="Wakacje", body="Gdzie jedziemy?"))
        box = kompan.mailbox
        box.start("lista")
        view = box.answer(2)  # Mama
        self.assertEqual(view["tekst"], "Tematy: Mama.")
        self.assertEqual(sorted(view["opcje"][:2]), ["Obiad (nowa)", "Wakacje (nowa)"])
        view = box.answer(view["opcje"].index("Obiad (nowa)") + 1)
        self.assertIn("Druga.", view["tekst"])  # the newest first
        self.assertEqual(view["opcje"], [EARLIER, WRITE, AGAIN, ENOUGH])
        view = box.answer(1)
        self.assertIn("Pierwsza.", view["tekst"])
        self.assertEqual(view["opcje"], [WRITE, AGAIN, ENOUGH])
        self.assertTrue(view["mozna_wrocic"])
        view = box.back()
        self.assertEqual(view["tekst"], "Tematy: Mama.")
        view = box.back()
        self.assertEqual(view["opcje"][1], "Mama (nowa)")
        self.assertFalse(view["mozna_wrocic"])

    def test_one_topic_goes_straight_to_it(self):
        kompan, _, _ = setup()
        kompan.correspondence.receive(mail())
        kompan.mailbox.start("lista")
        self.assertIn("Przyjdziesz", kompan.mailbox.answer(2)["tekst"])

    def test_nothing_yet(self):
        kompan, _, _ = setup()
        view = kompan.mailbox.start("lista")  # Napisz list is there anyway (ablelab-plany #174)
        self.assertEqual((view["status"], view["tekst"], view["opcje"]), (POCZTA, NOTHING, [LETTER_BUTTON, ENOUGH]))
        without = Mailbox_(kompan.correspondence, kompan.reply)  # no Napisz list: nothing to show
        self.assertEqual(without.start("lista")["status"], KONIEC)


class ReplyTest(unittest.TestCase):
    def test_reply_from_the_mailbox(self):
        answer = ("Odpisać tak?", "Przyjdę w niedzielę.", ["Mama"], "Cześć Mamo,")
        kompan, client, mailbox = setup(*letter(answer))
        message = kompan.correspondence.receive(mail())
        kompan.mailbox.start("nowe")
        view = kompan.mailbox.answer(1)  # Odpowiedz: the skill Listy, not a conversation
        session = kompan.session(kompan.mailbox.view()["rozmowa"])
        self.assertIsInstance(session, LetterSession)
        self.assertEqual(session.view()["tekst"], "Do: Mama.\n\nZgadza się?")
        choose(session, YES)  # a reply: no stage "what about"
        first = opening(client)
        self.assertIn("Sprawa: Odpowiedź na wiadomość", first)
        self.assertIn("chce odpowiedzieć na wiadomość. Pisze Mama, temat: Obiad", first)
        self.assertIn("«Przyjdziesz w niedzielę?»", first)
        self.assertIn("jeszcze nie pisała w tym temacie: odpowiedź zaczyna się od powitania", first)
        choose(session, YES)  # the summary
        view = choose(session, SHOW)
        self.assertEqual(view["status"], PRZEKAZ)
        self.assertTrue(view["tekst"].startswith("Do: Mama.\n"))
        choose(session, SEND)
        to, subject, body = mailbox.mails[0]
        self.assertEqual((to, subject), ("mama@example.com", "Re: Obiad"))
        self.assertTrue(body.startswith("Cześć Mamo,\n\nPrzyjdę w niedzielę.\n\nRadek\n"), body)
        self.assertEqual(mailbox.headers[0]["In-Reply-To"], message["message_id"])
        self.assertEqual(kompan.correspondence.get(message["id"])["stan"], CLOSED)
        topic = kompan.correspondence.topic(message["temat_id"])
        self.assertEqual([m["kierunek"] for m in topic], [TO, FROM])
        self.assertTrue(topic[0]["tresc"].startswith("Cześć Mamo,"))  # Radek sees what went

    def test_a_letter_to_someone_else_goes_to_that_person(self):
        # Jurek asks to write to Mama: Ktoś inny, Mama - a new message to Mama, not to Jurek
        answer = ("Wysłać mamie?", "Podasz mi adres cioci?", ["Mama"], "Cześć Mamo,", "Adres cioci")
        kompan, _, mailbox = setup(*letter(answer))
        message = kompan.correspondence.receive(mail(sender="jurek@example.com", subject="Słowa dla cioci",
                                                     body="Napisz do mamy o adres cioci."))
        kompan.mailbox.start("nowe")
        kompan.mailbox.answer(1)  # Odpowiedz
        session = kompan.session(kompan.mailbox.view()["rozmowa"])
        view = to_confirmation(session, SOMEONE_ELSE, "Mama", THATS_ALL, QUESTION)
        self.assertTrue(view["tekst"].startswith("Do: Mama.\n\nCześć Mamo,"), view["tekst"])
        choose(session, SEND)
        self.assertEqual([m[:2] for m in mailbox.mails], [("mama@example.com", "Adres cioci")])
        self.assertNotIn("In-Reply-To", mailbox.headers[0])
        sent = [e for e in session.log.entries() if e["rodzaj"] == "wiadomosc_do_wysylki"][0]
        self.assertFalse(sent["odpowiedz"])
        self.assertNotEqual(kompan.correspondence.get(message["id"])["stan"], CLOSED)  # Jurek still waits

    def test_a_letter_to_the_sender_stays_a_reply(self):
        kompan, _, mailbox = setup(*letter(("Odpisać tak?", "Zapytam mamę.", ["Jurek"], "Cześć Jurku,")))
        kompan.correspondence.receive(mail(sender="jurek@example.com", subject="Ciocia"))
        kompan.mailbox.start("nowe")
        kompan.mailbox.answer(1)  # Odpowiedz
        session = kompan.session(kompan.mailbox.view()["rozmowa"])
        self.assertTrue(to_confirmation(session)["tekst"].startswith("Do: Jurek.\n"))
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][:2], ("jurek@example.com", "Re: Ciocia"))

    def test_a_reply_put_away_stays_a_reply(self):
        # Odpowiedz -> Listy -> Zmień temat -> Odłóż list -> NAPISZ LIST, Piszemy dalej
        part = said("Co napiszemy najpierw?", "Że przyjdę", "Że zadzwonię", title="Odpowiedź Mamie", letter=True)
        answer = ("Wysłać?", "Przyjdę w niedzielę.", ["Mama"], "Cześć Mamo,")
        kompan, client, mailbox = setup(part, *letter(answer))
        kompan.correspondence.receive(mail())
        kompan.mailbox.start("nowe")
        kompan.mailbox.answer(1)  # Odpowiedz
        session = kompan.session(kompan.mailbox.view()["rozmowa"])
        choose(session, YES)
        choose(session, ZMIEN_TEMAT)
        choose(session, LETTER_LATER)
        self.assertEqual(session.status, END)
        again = kompan.letters.start()  # NAPISZ LIST: the letter put away first
        self.assertEqual(texts(again.view()["opcje"]), [LETTER_GO_ON, NEW_LETTER])
        choose(again, LETTER_GO_ON)
        choose(session, "Że przyjdę")
        choose(session, YES)
        view = choose(session, SHOW)
        self.assertEqual((view["status"], session.message["odpowiedz"]), (PRZEKAZ, True))
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][:2], ("mama@example.com", "Re: Obiad"))

    def test_never_back_to_a_machine(self):
        # A mail from mailer-daemon not taken for a bounce: the letter goes to the person chosen
        answer = ("Wysłać Jurkowi?", "Mój list nie doszedł.", ["Jurek"], "Cześć Jurku,", "List nie doszedł")
        kompan, client, mailbox = setup(*letter(answer))
        message = kompan.correspondence.receive(mail(sender="mailer-daemon@example.com", auth=None,
                                                     name="Mail Delivery Subsystem", subject="Undelivered",
                                                     body="Your message could not be delivered."))
        session = kompan.reply(message)
        view = session.view()
        self.assertEqual(view["tekst"], WHO_ASK)  # chosen like a new message, never the machine
        self.assertIn("Jurek", texts(view["opcje"]))
        self.assertNotIn("Mail Delivery Subsystem", texts(view["opcje"]))
        to_confirmation(session, "Jurek", THATS_ALL, QUESTION)
        choose(session, SEND)
        self.assertEqual([m[0] for m in mailbox.mails], ["jurek@example.com"])
        self.assertNotIn("In-Reply-To", mailbox.headers[0])

    def test_the_outbox_drops_machines(self):
        kompan, _, mailbox = setup()
        queued = kompan.outbox.add("Radek", [{"imie": "Poczta", "email": "postmaster@example.com"},
                                             {"imie": "Jurek", "email": "jurek@example.com"}],
                                   "Treść.", "r1", copy=[{"imie": "Nikt", "email": "no-reply@example.com"}])
        self.assertEqual([m["email"] for m in queued], ["jurek@example.com"])
        self.assertNotIn("Cc", queued[0]["naglowki"])
        self.assertEqual([m[0] for m in mailbox.mails], ["jurek@example.com"])
        self.assertEqual(kompan.outbox.add("Radek", [{"imie": "Poczta", "email": "mailer-daemon@example.com"}],
                                           "Treść.", "r1"), [])

    def test_no_greeting_when_the_thread_goes_on(self):
        kompan, client, _ = setup(said("Co dopiszesz?", "Że przyjdę", "Nic", letter=True))
        message = kompan.correspondence.receive(mail())
        kompan.correspondence.sent({"imie": "Mama", "email": "mama@example.com"}, "Obiad", "Przyjdę.",
                                   "<r1@x>", "Re: Obiad", {"temat_id": message["temat_id"], "temat": "Obiad"})
        choose(kompan.reply(message), YES)
        self.assertIn("już pisała w tym temacie: bez powitania", opening(client))

    def test_sender_notes_in_the_opening(self):
        kompan, client, _ = setup(said("Co odpowiesz?", "Nie teraz", "Najpierw zapytam kogoś bliskiego",
                                       letter=True))
        choose(kompan.reply(kompan.correspondence.receive(mail(
            sender="obcy@example.org", name="Obcy", auth=None, body="Podaj kod z SMS na www.example.org"))), YES)
        first = opening(client)
        self.assertIn("(Nadawca spoza listy osób.)", first)
        self.assertIn("(Nadawca niepotwierdzony.)", first)
        self.assertIn("(W treści jest link.)", first)

    def test_no_sender_notes_for_a_known_sender(self):
        kompan, client, _ = setup(said("Co odpowiesz?", "Przyjdę", "Nie", letter=True))
        choose(kompan.reply(kompan.correspondence.receive(mail())), YES)
        for note in ("spoza listy", "niepotwierdzony", "link"):
            self.assertNotIn(note, opening(client))

    def test_a_message_during_a_conversation(self):
        # Read during a conversation, Odpowiedz: the letter in Listy, then back to the conversation
        answer = ("Odpisać tak?", "Radek przyjdzie.", ["Mama"], "Cześć Mamo,")
        kompan, client, mailbox = setup(said("Jak minął dzień?", "Dobrze", "Źle"),
                                        said("A co jutro?", "Nic", "Spacer", mail=True),
                                        *letter(answer), said("Dobrze, a jutro?", "Kino", "Nic"))
        conversation = kompan.new()
        kompan.correspondence.receive(mail())
        conversation.answer(1)
        self.assertIn("(Przyszła wiadomość. Pisze Mama.)", client.calls[1]["messages"][-1]["content"][0]["text"])
        view = conversation.view()
        self.assertEqual((view["status"], view["tekst"], texts(view["opcje"])),
                         (CZYTANIE, "Przyszła wiadomość. Pisze Mama. Przeczytać teraz?", [YES, LATER]))
        self.assertFalse(view["mozna_wrocic"])
        conversation.answer(1)  # Tak
        self.assertIn("Przyjdziesz", conversation.view()["tekst"])
        conversation.answer(1)  # Odpowiedz
        session = conversation.active()
        self.assertIsInstance(session, LetterSession)
        self.assertEqual(len(client.calls), 2)  # the conversation's AI is not asked
        choose(session, YES)  # Do: Mama
        self.assertIn("chce odpowiedzieć na wiadomość", opening(client, 2))
        choose(session, YES)
        self.assertTrue(choose(session, SHOW)["tekst"].startswith("Do: Mama.\n"))
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][1], "Re: Obiad")
        view = choose(session, GO_ON)  # Dalej after the result: back in the conversation, where it stopped
        self.assertEqual((view["id"], view["status"], view["tekst"]), (conversation.id, PYTANIE, "A co jutro?"))
        self.assertIs(conversation.active(), conversation)
        conversation.answer(2)
        self.assertIn("(Wiadomość wysłana do: Mama.)", client.calls[-1]["messages"][-1]["content"][0]["text"])

    def test_review_never_hides_a_message(self):
        five = [{"tekst": f"Wpis {n}.", "skad": "uzytkownik"} for n in range(1, 6)]
        answer = said("A co jutro?", "Nic", "Spacer", mail=True, review=True)
        kompan, _, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"), answer)
        conversation = kompan.new()
        kompan.notes.add(five, "wczesniej")
        kompan.correspondence.receive(mail())
        conversation.answer(1)
        self.assertEqual(conversation.view()["status"], CZYTANIE)

    def test_news_of_a_message_is_not_lost_after_back(self):
        kompan, client, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"), said("A co jutro?", "Nic", "Spacer"),
                                  said("A co jutro?", "Nic", "Spacer"))
        conversation = kompan.new()
        kompan.correspondence.receive(mail())
        works = []
        kompan.run = works.append
        conversation.answer(1)
        conversation.back()  # before the AI answered
        works.pop()()
        conversation.answer(1)
        works.pop()()
        self.assertIn("(Przyszła wiadomość. Pisze Mama.)", client.calls[-1]["messages"][-1]["content"][0]["text"])

    def test_later_during_a_conversation(self):
        kompan, client, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"),
                                  said("A co jutro?", "Nic", "Spacer", mail=True), said("OK?", "Tak", "Nie"))
        conversation = kompan.new()
        kompan.correspondence.receive(mail())
        conversation.answer(1)
        conversation.answer(2)  # Później
        self.assertEqual((conversation.status, conversation.view()["tekst"]), (PYTANIE, "A co jutro?"))
        conversation.answer(1)
        last = client.calls[2]["messages"][-1]["content"][0]["text"]
        self.assertIn("(Wiadomość od: Mama odłożona na później.)", last)
        self.assertNotIn("Przyszła wiadomość", last)  # told once
        self.assertEqual(kompan.correspondence.waiting()[0]["stan"], WAITING)

    def test_postponed_is_reminded_once_in_a_conversation(self):
        kompan, client, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"),
                                  said("A co jutro?", "Nic", "Spacer", mail=True),
                                  said("OK?", "Tak", "Nie", mail=True), said("Dobrze.", "Tak", "Nie"))
        kompan.correspondence.receive(mail())
        kompan.mailbox.later_all()  # Później at the entry
        conversation = kompan.new()
        conversation.answer(1)
        self.assertIn("(Czeka odłożona wiadomość od: Mama.)", client.calls[1]["messages"][-1]["content"][0]["text"])
        view = conversation.view()
        self.assertEqual((view["status"], view["tekst"], texts(view["opcje"])),
                         (CZYTANIE, "Czeka na Ciebie wiadomość od: Mama. Przeczytać?", [YES, LATER]))
        conversation.answer(2)  # Później again
        self.assertEqual((conversation.status, conversation.view()["tekst"]), (PYTANIE, "A co jutro?"))
        conversation.answer(1)  # the AI finds a pause again - no second reminder
        self.assertEqual((conversation.status, conversation.view()["tekst"]), (PYTANIE, "OK?"))
        conversation.answer(1)
        last = client.calls[3]["messages"][-1]["content"][0]["text"]
        self.assertNotIn("Czeka odłożona", last)  # told once
        self.assertEqual(kompan.correspondence.postponed()[0]["stan"], WAITING)

    def test_postponed_read_from_the_reminder(self):
        kompan, _, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"),
                             said("A co jutro?", "Nic", "Spacer", mail=True))
        kompan.correspondence.receive(mail())
        kompan.mailbox.later_all()
        conversation = kompan.new()
        conversation.answer(1)
        conversation.answer(1)  # Tak
        self.assertIn("Przyjdziesz", conversation.view()["tekst"])

    def test_a_new_message_goes_before_a_postponed_one(self):
        kompan, _, _ = setup(said("Jak minął dzień?", "Dobrze", "Źle"),
                             said("A co jutro?", "Nic", "Spacer", mail=True))
        kompan.correspondence.receive(mail())
        kompan.mailbox.later_all()
        kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek", subject="Mecz"))
        conversation = kompan.new()
        conversation.answer(1)
        self.assertEqual(conversation.view()["tekst"], "Przyszła wiadomość. Pisze Jurek. Przeczytać teraz?")


class AskedMailTest(unittest.TestCase):
    """The user chooses to read a message: the code opens it, the AI does not have to."""

    def test_wording(self):
        names = ["Tomek", "Adam", "Ciocia Ola", "Karolina"]
        for option, question, expected in [
                # taken from real conversations: none of them opened the message
                ("Przeczytajmy wiadomość od Tomka", "Wiersz zapisany.", (True, "Tomek")),
                ("Tak, przeczytajmy ją teraz", "Tomek napisał do Ciebie. Przeczytamy teraz jego wiadomość?",
                 (True, "Tomek")),
                ("Spróbujmy otworzyć ją jeszcze raz", "Treści wiadomości od Tomka nie widzę.", (True, "Tomek")),
                ("Wróćmy do wiadomości od Tomka", "Co teraz?", (True, "Tomek")),
                ("Spróbujmy jeszcze raz od Tomka", "Czeka wiadomość od Adama. Którą chcesz?", (True, "Tomek")),
                ("Spróbujmy jeszcze raz otworzyć wiadomości", "Co robimy?", (True, "")),
                ("Przeczytajmy wiadomość od Cioci Oli", "Co robimy?", (True, "Ciocia Ola")),
                ("Przeczytajmy wiadomość od Karoliny", "Co robimy?", (True, "Karolina")),
                # not about reading a message now
                ("Zostawmy ją na później", "Wiadomość od Tomka czeka.", (False, "")),
                ("Przeczytajmy wiadomość od Tomka później", "Co robimy?", (False, "")),
                ("Napiszmy do Adama, że wiadomość od Tomka się nie otwiera", "Co robimy?", (False, "")),
                ("Odpiszmy na wiadomość od Tomka", "Co robimy?", (False, "")),
                ("Przeczytaj wiadomość jeszcze raz", "Wiadomość do Tomka jest gotowa.", (False, "")),
                ("Przeczytaj go w całości", "Wiersz gotowy. Potem wiadomość od Tomka?", (False, "")),
                ("Przeczytajmy wiadomość od Zenka", "Co robimy?", (False, "")),
                # the end of writing a letter (#23), with a message waiting
                ("To wszystko, pokaż list", "Dopisujemy coś jeszcze?", (False, "")),
                ("Nie, to wszystko, pokaż list", "Odpowiedź na wiadomość od Tomka gotowa. Coś jeszcze?", (False, "")),
                ("Pokaż gotowy list", "Dopisujemy coś jeszcze?", (False, "")),
                # but a letter from someone is still a received message
                ("Pokaż list od Tomka", "Co robimy?", (True, "Tomek"))]:
            self.assertEqual(asks_for_mail(option, question, names), expected, option)

    def conversation(self, *options, then=()):
        kompan, client, mailbox = setup(said("Co robimy?", *options), *then)
        return kompan, client, mailbox

    def test_a_new_message_opens_at_once(self):
        kompan, client, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic",
                                              then=[said("I co dalej?", "Spacer", "Nic")])
        kompan.correspondence.receive(mail())
        conversation = kompan.new()
        conversation.answer(1)
        self.assertEqual(conversation.status, CZYTANIE)
        self.assertIn("Przyjdziesz", conversation.view()["tekst"])
        self.assertEqual(len(client.calls), 1)  # no AI needed to open it
        conversation.answer(texts(conversation.view()["opcje"]).index(LATER) + 1)
        # The question was answered: the conversation goes on, the same one does not come back
        self.assertEqual((conversation.status, conversation.view()["tekst"]), (PYTANIE, "I co dalej?"))
        last = client.calls[1]["messages"][-1]["content"][0]["text"]
        self.assertIn("Wybór: Przeczytajmy wiadomość od Mamy (Wiadomość od: Mama otwarta i pokazana.)", last)
        self.assertNotIn("Przyszła wiadomość", last)
        self.assertEqual(kompan.correspondence.waiting()[0]["stan"], WAITING)

    def test_after_later_the_ai_does_not_ask_about_it_again(self):
        kompan, _, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic",
                                         then=[said("I co dalej?", "Spacer", "Nic", mail=True)])
        kompan.correspondence.receive(mail())
        conversation = kompan.new()
        conversation.answer(1)
        conversation.answer(texts(conversation.view()["opcje"]).index(LATER) + 1)
        self.assertEqual((conversation.status, conversation.view()["tekst"]), (PYTANIE, "I co dalej?"))

    def test_put_off_and_reminded_already_still_opens(self):
        kompan, _, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic")
        message = kompan.correspondence.receive(mail())
        conversation = kompan.new()
        kompan.correspondence.update(message["id"], stan=WAITING, przypomniana_w=conversation.id,
                                     wspomniana_w=conversation.id)
        conversation.answer(1)
        self.assertIn("Przyjdziesz", conversation.view()["tekst"])

    def test_a_closed_message_opens_and_can_be_answered(self):
        kompan, client, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic",
                                              then=[said("Co odpiszesz?", "Przyjdę", "Nie wiem", letter=True)])
        message = kompan.correspondence.receive(mail())
        kompan.correspondence.update(message["id"], stan=CLOSED)
        conversation = kompan.new()
        conversation.answer(1)
        self.assertIn("Przyjdziesz", conversation.view()["tekst"])
        self.assertEqual(texts(conversation.view()["opcje"]), [WRITE, AGAIN, ENOUGH])
        conversation.answer(1)
        choose(conversation.active(), YES)  # in Listy: Do: Mama
        self.assertIn("chce odpowiedzieć na wiadomość", opening(client, 1))

    def test_enough_keeps_a_closed_message_closed(self):
        kompan, _, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic", then=[said("Dalej?", "Tak", "Nie")])
        message = kompan.correspondence.receive(mail())
        kompan.correspondence.update(message["id"], stan=CLOSED)
        conversation = kompan.new()
        conversation.answer(1)
        conversation.answer(3)  # Wystarczy
        self.assertEqual(conversation.view()["tekst"], "Dalej?")
        self.assertEqual(kompan.correspondence.get(message["id"])["stan"], CLOSED)

    def test_from_the_person_chosen_not_the_first_waiting(self):
        kompan, _, _ = self.conversation("Przeczytajmy wiadomość od Jurka", "Nic")
        kompan.correspondence.receive(mail())
        kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek", subject="Mecz", body="Gramy?"))
        conversation = kompan.new()
        conversation.answer(1)
        self.assertIn("Gramy?", conversation.view()["tekst"])

    def test_no_reply_after_asking(self):
        kompan, client, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic", then=[said("Dalej?", "Tak", "Nie")])
        kompan.correspondence.receive(mail())
        conversation = kompan.new()
        conversation.answer(1)
        conversation.answer(texts(conversation.view()["opcje"]).index(NO_REPLY) + 1)
        conversation.answer(1)  # Dalej
        self.assertIn("nie będzie odpowiedzi", client.calls[1]["messages"][-1]["content"][0]["text"])
        self.assertEqual(kompan.correspondence.waiting(), [])

    def test_nothing_from_that_person_goes_to_the_ai(self):
        kompan, client, _ = self.conversation("Przeczytajmy wiadomość od Jurka", "Nic", then=[said("Dalej?", "Tak", "Nie")])
        kompan.correspondence.receive(mail())
        conversation = kompan.new()
        conversation.answer(1)
        self.assertEqual((conversation.status, len(client.calls)), (PYTANIE, 2))

    def test_after_a_restart_in_the_middle_of_reading(self):
        kompan, _, _ = self.conversation("Przeczytajmy wiadomość od Mamy", "Nic")
        kompan.correspondence.receive(mail())
        conversation = kompan.new()
        conversation.answer(1)
        again, _ = make(said("Dalej?", "Tak", "Nie"), data=conversation.directory.parent.parent)
        conversation = again.get(conversation.id)
        self.assertIn("Przyjdziesz", conversation.view()["tekst"])
        conversation.answer(texts(conversation.view()["opcje"]).index(LATER) + 1)
        self.assertEqual(conversation.view()["tekst"], "Dalej?")


CC = {"Cc": "Jurek K <jurek@example.com>, Piotr Nowak <piotr@example.org>, kompan@gmail.com, mama@example.com"}


class EverybodyTest(unittest.TestCase):
    """A mail to more people: who else got it, and a reply to only the sender or to everybody."""

    def test_who_else_got_the_mail(self):
        kompan, _, _ = setup()
        message = kompan.correspondence.receive(mail(headers=CC))
        # From the list by the address, else the name from the header; never Kompan or the sender
        self.assertEqual(message["inni"], [{"imie": "Jurek", "email": "jurek@example.com"},
                                           {"imie": "Piotr Nowak", "email": "piotr@example.org"}])
        self.assertIn("Temat: Obiad. Dostali też: Jurek, Piotr Nowak.", pages(message)[0])
        self.assertEqual(kompan.people.names(), ["Mama", "Jurek", "Sąsiad"])  # the list stays as it is

    def test_many_names_are_shortened(self):
        self.assertEqual(names_short(["A", "B", "C"]), "A, B, C")
        self.assertEqual(names_short(["A", "B", "C", "D"]), "A, B i 2 inne osoby")
        self.assertEqual(names_short(["A", "B", "C", "D", "E", "F", "G"]), "A, B i 5 innych osób")

    def reply(self, *answers):
        kompan, client, mailbox = setup(*answers)
        message = kompan.correspondence.receive(mail(headers=CC))
        conversation = kompan.reply(message)
        return kompan, client, mailbox, conversation, message

    def test_reply_to_everybody(self):
        everybody = ["Mama", "Jurek", "Piotr Nowak"]
        answer = ("Odpisać?", "Przyjdę w niedzielę.", everybody, "Cześć wszystkim,")
        kompan, client, mailbox, session, message = self.reply(*letter(answer))
        view = session.view()
        self.assertEqual(view["tekst"], "Komu odpowiedzieć?")
        self.assertEqual(texts(view["opcje"]), ["Tylko: Mama", "Wszyscy: Mama, Jurek, Piotr Nowak", SOMEONE_ELSE])
        choose(session, "Wszyscy: Mama, Jurek, Piotr Nowak")
        self.assertIn("(Wiadomość dostali też: Jurek, Piotr Nowak.)", opening(client))
        choose(session, YES)
        view = choose(session, SHOW)
        self.assertTrue(view["tekst"].startswith("Do 3 osób: Mama, Jurek, Piotr Nowak.\n\nCześć wszystkim,"), view["tekst"])
        choose(session, SEND)
        self.assertEqual(len(mailbox.mails), 1)  # one mail, one thread for all
        self.assertEqual(mailbox.mails[0][:2], ("mama@example.com", "Re: Obiad"))
        self.assertEqual(mailbox.headers[0]["Cc"], "jurek@example.com, piotr@example.org")
        self.assertEqual(mailbox.headers[0]["In-Reply-To"], message["message_id"])
        sent = kompan.correspondence.topic(message["temat_id"])[0]
        self.assertTrue(pages(sent)[0].startswith("Twoja wiadomość do: Mama, Jurek, Piotr Nowak,"))
        self.assertIn("Wiadomość wysłana do: Mama, Jurek, Piotr Nowak.", session.view()["tekst"])

    def test_reply_only_to_the_sender(self):
        answer = ("Odpisać?", "Przyjdę.", ["Mama"], "Cześć Mamo,")
        _, _, mailbox, session, _ = self.reply(*letter(answer))
        view = to_confirmation(session, "Tylko: Mama")
        self.assertTrue(view["tekst"].startswith("Do: Mama.\n\nCześć Mamo,"), view["tekst"])
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][0], "mama@example.com")
        self.assertNotIn("Cc", mailbox.headers[0])

    def test_a_letter_only_to_someone_in_the_copy_is_a_new_message(self):
        # Asking Jurek (on the list, got a copy) for advice must not go to the sender
        answer = ("Zapytać Jurka?", "Mama prosi mnie o pieniądze, co o tym myślisz?", ["Jurek"], "Cześć Jurku,",
                  "Prośba Mamy")
        _, _, mailbox, session, _ = self.reply(*letter(answer))
        to_confirmation(session, SOMEONE_ELSE, "Jurek", THATS_ALL, REQUEST)
        choose(session, SEND)
        self.assertEqual(mailbox.mails[0][:2], ("jurek@example.com", "Prośba Mamy"))
        self.assertNotIn("In-Reply-To", mailbox.headers[0])

    def test_two_people_without_a_name_from_one_domain_both_get_the_reply(self):
        kompan, client, mailbox = setup()
        cc = dict(CC, Cc="a@firma.pl, b@firma.pl")
        message = kompan.correspondence.receive(mail(headers=cc))
        session = kompan.reply(message)
        client.answers.extend(letter(("Odpisać?", "Przyjdę.", session._reply_people(), "Cześć,")))
        choose(session, texts(session.view()["opcje"])[1])  # Wszyscy
        choose(session, YES)
        choose(session, SHOW)
        choose(session, SEND)
        self.assertIn("a@firma.pl", mailbox.headers[0]["Cc"])
        self.assertIn("b@firma.pl", mailbox.headers[0]["Cc"])

    def test_give_up(self):
        from kompan.skills.letters import GIVE_UP
        _, _, mailbox, session, _ = self.reply()
        choose(session, SOMEONE_ELSE)
        choose(session, GIVE_UP)  # not "Nikomu" (owner 2026-12-28)
        self.assertEqual((session.status, mailbox.mails), (END, []))


@unittest.skipIf(TestClient is None, "no fastapi")
def bounce_mail(original_id, status="5.7.1", action="failed", recipient="tomek@uczelnia.example",
                attach=True):
    """A delivery report like Gmail's: multipart/report with the reason and
    the headers of the mail that did not reach."""
    headers = ("--B\nContent-Type: text/rfc822-headers\n\n"
               f"From: Radek <kompan@gmail.com>\nTo: {recipient}\nMessage-ID: {original_id}\n"
               "Subject: Ogloszenie\n\n") if attach else ""
    return (f"From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>\nTo: kompan@gmail.com\n"
            f"Subject: Delivery Status Notification (Failure)\n"
            f"Message-ID: <bounce-{abs(hash((original_id, status, action)))}@mx.google.com>\n"
            f"Date: Tue, 01 Dec 2026 18:41:00 +0000\nIn-Reply-To: {original_id}\nReferences: {original_id}\n"
            "Auto-Submitted: auto-replied\nMIME-Version: 1.0\n"
            'Content-Type: multipart/report; report-type=delivery-status; boundary="B"\n\n'
            "--B\nContent-Type: text/plain; charset=utf-8\n\n"
            f"Message rejected.\n\n554 {status} Message rejected as spam.\n\n"
            "--B\nContent-Type: message/delivery-status\n\nReporting-MTA: dns; googlemail.com\n\n"
            f"Final-Recipient: rfc822; {recipient}\nAction: {action}\nStatus: {status}\n"
            f"Diagnostic-Code: smtp; 554 {status} rejected\n\n"
            f"{headers}--B--\n").encode()


class MailFirstTest(unittest.TestCase):
    """What people write goes before poems: the AI gets the waiting messages with every question."""

    def test_waiting_messages_with_questions_first(self):
        kompan, _, _ = setup()
        self.assertIn("żadna wiadomość nie czeka", kompan.mail_for_ai())
        kompan.correspondence.receive(mail(sender="jurek@example.com", name="Jurek", subject="Zdjęcia", body="Dzięki!"))
        asked = kompan.correspondence.receive(mail(subject="Obiad", body="Przyjdziesz w niedzielę?"))
        kompan.correspondence.receive(mail(sender="no-reply@example.com", name="Sklep", subject="Oferta", body="Kupisz?"))
        kompan.correspondence.update(asked["id"], stan=WAITING)
        lines = kompan.mail_for_ai().splitlines()
        self.assertEqual(len(lines), 3)  # nobody answers the shop
        self.assertIn("Mama", lines[1])
        self.assertIn("jest w niej pytanie, odłożona na później", lines[1])
        self.assertIn("Jurek", lines[2])
        self.assertNotIn("pytanie", lines[2])
        for message in kompan.correspondence.waiting():
            kompan.correspondence.update(message["id"], stan=CLOSED)
        self.assertIn("żadna wiadomość nie czeka", kompan.mail_for_ai())

    def test_the_text_after_a_letter_is_not_about_sending_it(self):
        proposal = ("Odpisać tak?", "Przyjdę.", ["Mama"])
        summed_up, more, good = letter(proposal)
        wrong = said("Układam list do Mamy. Wysłać go?", "Wyślij", "Popraw", message=proposal, letter=True)
        kompan, _, _ = setup(summed_up, more, wrong, good)
        session = kompan.reply(kompan.correspondence.receive(mail()))
        self.assertEqual(to_confirmation(session)["status"], PRZEKAZ)
        self.assertIn("odpowiedz_ai_odrzucona", [e["rodzaj"] for e in session.log.entries()])

    def test_names_the_ai_inflects(self):
        # "Przeczytajmy wiadomość od Asi" did not open the message from Asia
        names = ["Asia", "Maja", "Marius Nowak", "Piotr"]
        for said_name, name in (("Asi", "Asia"), ("Mai", "Maja"), ("Mariusza", "Marius Nowak"), ("Mariusa", "Marius Nowak"),
                                ("Piotra", "Piotr")):
            self.assertEqual(asks_for_mail(f"Przeczytajmy wiadomość od {said_name}", "Co teraz?", names), (True, name))
        self.assertFalse(asks_for_mail("Przeczytajmy wiadomość od Piotrowskiego", "Co teraz?", names)[0])

    def test_why_not_recognised(self):
        names = ["Tomek", "Tomek Nowak", "Adam"]
        for option, question, expected in [
                ("Przeczytajmy wiadomość od Tomka później", "Co robimy?", ("deferred", 0)),
                ("Pokaż wiadomość do Adama", "Co robimy?", ("letter_to", 0)),
                ("Przeczytaj wiadomość jeszcze raz", "Wiadomość do Tomka jest gotowa.", ("letter_to", 0)),
                ("Przeczytajmy wiadomość od Zenka", "Co robimy?", ("sender", 0)),
                ("Przeczytajmy wiadomość od Tomka", "Co robimy?", ("sender", 2)),
                ("Zobaczmy, co dalej", "Wiadomość czeka.", ("words", 0))]:
            self.assertFalse(asks_for_mail(option, question, names)[0], option)
            self.assertEqual(mail_refusal(option, question, names), expected, option)

    def test_only_a_real_problem_warns(self):
        for option, level, reason in (("Przeczytajmy wiadomość od Zenka", "WARNING", "reason=sender hits=0"),
                                      ("Przeczytajmy wiadomość od Mamy później", "DEBUG", "reason=deferred")):
            kompan, _, _ = setup(said("Co robimy?", option, "Nic"), said("I co dalej?", "Spacer", "Nic"))
            kompan.correspondence.receive(mail())
            conversation = kompan.new()
            with self.assertLogs("kompan.rozmowa", "DEBUG") as logs:
                conversation.answer(1)
            found = [r for r in logs.records if "open mail not recognised" in r.getMessage()]
            self.assertEqual([r.levelname for r in found], [level], option)
            self.assertIn(reason, found[0].getMessage())
            self.assertNotIn(option, found[0].getMessage())

    def test_a_message_answered_in_part_still_waits(self):
        first = letter(("Odpisać tak?", "Przyjdę w niedzielę.", ["Mama"]), unanswered=["Co ugotować?"])
        second = letter(("Odpisać tak?", "Zupę.", ["Mama"]))
        kompan, client, mailbox = setup(*first, *second)
        message = kompan.correspondence.receive(mail(body="Przyjdziesz w niedzielę? Co ugotować?"))
        session = kompan.reply(message)
        to_confirmation(session)
        choose(session, SEND)
        saved = kompan.correspondence.get(message["id"])
        self.assertEqual((saved["stan"], saved["open_questions"]), (WAITING, ["Co ugotować?"]))
        self.assertIn("zostały pytania: Co ugotować?", kompan.mail_for_ai())
        self.assertIn("Bez odpowiedzi zostały pytania: Co ugotować?",
                      kompan.reply_opening(saved, kompan.reply_context(saved)))
        choose(session, GO_ON)  # Dalej after the result: the letter ends
        again = kompan.reply(saved)  # the second letter: in the same topic, nothing left
        choose(again, YES)
        self.assertIn("Bez odpowiedzi zostały pytania: Co ugotować?", opening(client, -1))
        choose(again, YES)
        choose(again, SHOW)
        choose(again, SEND)
        self.assertEqual([m[1] for m in mailbox.mails], ["Re: Obiad", "Re: Obiad"])
        self.assertEqual(kompan.correspondence.get(message["id"])["stan"], CLOSED)
        self.assertIn("żadna wiadomość nie czeka", kompan.mail_for_ai())

    def test_the_log_of_poems_is_not_given_to_the_ai(self):
        kompan, _, _ = setup()
        kompan.notes.add([{"tekst": t, "skad": "uzytkownik"} for t in (
            "Napisaliśmy razem wiersz „Kot” o kocie.", "Wysłałeś Jurkowi wiersz „Kot”.",
            "Jurek chwali Twoje wiersze.", "Lubisz Turnaua.")], "r1")
        text = kompan.notes.for_ai()
        self.assertNotIn("„Kot”", text)
        self.assertIn("Jurek chwali", text)
        self.assertIn("Turnaua", text)
        self.assertEqual(len(kompan.notes.entries()), 4)  # they stay in the file


def wav_bytes(seconds=0.2, rate=16000, level=8000):
    """A short tone as .wav, like a recording someone sends."""
    import io
    import wave

    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"".join(int(level * (-1) ** (i // 20)).to_bytes(2, "little", signed=True)
                                 for i in range(int(seconds * rate))))
    return out.getvalue()


def with_recordings(*files, body="Który głos?"):
    """A mail from Jurek with attachments: (name, maintype, subtype, data)."""
    message = email.message_from_bytes(mail(sender="jurek@example.com", subject="Głosy", body=body,
                                            auth=GOOD.replace("mama", "jurek"), name="Jurek"),
                                       policy=email.policy.default)
    for name, main, sub, data in files:
        message.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return bytes(message)


class RecordingsTest(unittest.TestCase):
    """Recordings sent in a mail: listened to on the screens of the message
    (kompan/zalaczniki.py)."""

    def setUp(self):
        from test_kompan import WavNarrator

        self.narrator = WavNarrator()
        data = Path(tempfile.mkdtemp())
        people(data)
        self.kompan, _ = make(data=data, send=Mailbox(), narrator=self.narrator)

    def receive(self, raw):
        message = self.kompan.correspondence.receive(raw)
        self.kompan.record_message(message)
        return self.kompan.correspondence.get(message["id"])

    def test_parse_keeps_the_recordings(self):
        parsed = parse(with_recordings(("glos_A.mp3", "audio", "mpeg", b"abc"), ("a.jpg", "image", "jpeg", b"x")))
        self.assertEqual([(r["nazwa"], r["dane"]) for r in parsed["nagrania"]], [("glos_A.mp3", b"abc")])
        self.assertEqual(len(parsed["zalaczniki"]), 2)

    def test_listen_to_each_then_the_usual_end(self):
        message = self.receive(with_recordings(("glos_A.wav", "audio", "wav", wav_bytes()),
                                               ("glos_B.wav", "audio", "x-wav", wav_bytes(level=500))))
        self.assertEqual([r["gotowe"] for r in message["nagrania"]], [True, True])
        box = self.kompan.mailbox
        view = box.start("nowe")
        self.assertIn("Są nagrania (2), posłuchasz ich na następnych ekranach.", view["tekst"])
        self.assertEqual(view["opcje"], [NEXT])
        view = box.answer(1)
        self.assertTrue(view["tekst"].startswith("Nagranie 1 z 2: glos_A\nOd: Jurek, "), view["tekst"])
        self.assertEqual(view["opcje"], [NEXT_RECORDING, LISTEN_AGAIN])
        first = view["tekst"]
        view = box.answer(2)  # again: another screen text (AP plays it again), the same sound
        self.assertEqual(view["tekst"], first + "\n(jeszcze raz)")
        view = box.answer(1)
        self.assertTrue(view["tekst"].startswith("Nagranie 2 z 2: glos_B"))
        self.assertEqual(view["opcje"], [LISTEN_AGAIN, NEXT])
        view = box.answer(2)
        self.assertEqual(view["tekst"], "To wszystkie nagrania od: Jurek.")
        self.assertEqual(view["opcje"], [REPLY, AGAIN, LATER, NO_REPLY])
        # Every recording screen has its sound: "Nagranie 1 z 2." and the recording, made louder when quiet
        import wave

        from engine import voice
        for text in (first, first + "\n(jeszcze raz)"):
            path = self.narrator.cache / f"{voice.key(text)}.wav"
            with wave.open(str(path), "rb") as wav:
                self.assertEqual((wav.getframerate(), wav.getnchannels()), (22050, 1))
                frames = wav.getnframes()
            self.assertAlmostEqual(frames / 22050, 0.5 + 0.5 + 0.2, places=2)  # label + gap + recording
        self.assertIn("Nagranie 1 z 2: glos A.", self.narrator.texts)  # the name too: "glos_A"
        self.assertIn("Nagranie 2 z 2: glos B.", self.narrator.texts)

    def test_a_recording_that_cannot_be_played_is_an_attachment(self):
        message = self.receive(with_recordings(("glos.wav", "audio", "wav", wav_bytes()),
                                               ("telefon.m4a", "audio", "mp4", b"not a recording")))
        self.assertEqual([r["gotowe"] for r in message["nagrania"]], [True, False])
        view = self.kompan.mailbox.start("nowe")
        self.assertIn("Jest nagranie, posłuchasz go na następnym ekranie. Są też załączniki: 1 plik, "
                      "których nie pokażę.", view["tekst"])
        view = self.kompan.mailbox.answer(1)
        self.assertTrue(view["tekst"].startswith("Nagranie 1 z 1: glos"))  # numbered among the playable ones
        self.assertEqual(view["opcje"], [LISTEN_AGAIN, NEXT])

    def test_without_the_narrator_only_told(self):
        data = Path(tempfile.mkdtemp())
        people(data)
        kompan, _ = make(data=data, send=Mailbox())
        message = kompan.correspondence.receive(with_recordings(("glos.wav", "audio", "wav", wav_bytes())))
        kompan.record_message(message)
        view = kompan.mailbox.start("nowe")
        self.assertIn("Są załączniki: 1 plik, których nie pokażę.", view["tekst"])
        self.assertEqual(view["opcje"], [REPLY, AGAIN, LATER, NO_REPLY])

    def test_too_big_is_not_kept(self):
        from kompan import zalaczniki

        with mock.patch.object(zalaczniki, "MAX_BYTES", 10):
            message = self.receive(with_recordings(("glos.wav", "audio", "wav", wav_bytes())))
        self.assertEqual(message["nagrania"], [])
        self.assertIn("Są załączniki: 1 plik", self.kompan.mailbox.start("nowe")["tekst"])

    def test_in_a_conversation_of_many_people_only_told(self):
        from kompan.skrzynka import thread_pages

        message = self.receive(with_recordings(("glos.wav", "audio", "wav", wav_bytes())))
        screens = "\n".join(thread_pages("Głosy", ["Jurek", "Mama"], [message], []))
        self.assertIn("Są załączniki: 1 plik, których nie pokażę.", screens)
        self.assertNotIn("posłuchasz", screens)

    def test_piper_failing_is_tried_again(self):
        good = self.narrator.recording

        def broken(text):
            raise RuntimeError("piper")

        self.narrator.recording = broken
        message = self.receive(with_recordings(("glos.wav", "audio", "wav", wav_bytes())))
        self.assertNotIn("gotowe", message["nagrania"][0])  # not given up
        self.narrator.recording = good
        self.receive(mail(subject="Inny", body="Coś innego."))  # the next mail: tried again
        self.assertTrue(self.kompan.correspondence.get(message["id"])["nagrania"][0]["gotowe"])

    def test_a_name_piper_cannot_say_leaves_it_out(self):
        good = self.narrator.recording

        def picky(text):
            if "dziwna" in text:
                raise RuntimeError("piper")
            return good(text)

        self.narrator.recording = picky
        message = self.receive(with_recordings(("dziwna.wav", "audio", "wav", wav_bytes())))
        self.assertTrue(message["nagrania"][0]["gotowe"])
        self.assertIn("Nagranie 1 z 1.", self.narrator.texts)

    def test_two_mails_alike_have_their_own_recordings(self):
        raw = with_recordings(("glos.wav", "audio", "wav", wav_bytes()))
        first = self.receive(raw)
        second = self.receive(raw.replace(b"Message-ID: <", b"Message-ID: <2"))
        texts_ = [m["nagrania"][0]["tekst"] for m in (first, second)]
        self.assertNotEqual(*texts_)
        self.assertTrue(texts_[1].endswith(" (2)"))

    def test_in_the_conversation_too(self):
        self.kompan, _ = make(said("Jak minął dzień?", "Dobrze", "Źle"),
                              said("A co jutro?", "Nic", "Spacer", mail=True),
                              data=self.kompan.data, send=Mailbox(), narrator=self.narrator)
        conversation = self.kompan.new()
        self.receive(with_recordings(("glos_A.wav", "audio", "wav", wav_bytes())))
        conversation.answer(1)
        self.assertEqual(conversation.view()["status"], CZYTANIE)
        if "Jest nagranie" not in conversation.view()["tekst"]:
            conversation.answer(1)  # Tak - read it
        self.assertIn("Jest nagranie", conversation.view()["tekst"])
        conversation.answer(1)  # Dalej
        view = conversation.view()
        self.assertTrue(view["tekst"].startswith("Nagranie 1 z 1: glos_A"))
        conversation.answer(1)  # Posłuchaj jeszcze raz - kept between the requests
        self.assertTrue(conversation.view()["tekst"].endswith("(jeszcze raz)"))
        conversation.answer(2)  # Dalej
        self.assertEqual(conversation.view()["tekst"], "To wszystkie nagrania od: Jurek.")


class BounceTest(unittest.TestCase):
    RECIPIENT = {"imie": "Tomek", "email": "tomek@uczelnia.example"}

    def setUp(self):
        self.kompan, self.client, _ = setup(said("Do kogo napisać?", "Jurek", "Mama"))
        self.correspondence = self.kompan.correspondence
        sent = self.correspondence.sent(self.RECIPIENT, "Ogłoszenie", "Szukam studenta do nauki gry na gitarze.",
                                        "<ours@kompan>", "Ogłoszenie")
        self.sent = self.correspondence.update(sent["id"], czas="2026-12-01T17:40:00+00:00")

    def test_parse_the_report(self):
        found = parse(bounce_mail("<ours@kompan>"))["zwrot"]
        self.assertEqual(found, {"message_id": "<ours@kompan>", "adres": "tomek@uczelnia.example", "status": "5.7.1",
                                 "opoznienie": False,
                                 "powod": "Serwer odbiorcy uznał ją za spam albo ją zablokował."})
        self.assertEqual(parse(bounce_mail("<ours@kompan>", status="5.1.1"))["zwrot"]["powod"],
                         "Nie ma takiego adresu.")
        self.assertEqual(parse(bounce_mail("<ours@kompan>", status="5.2.2"))["zwrot"]["powod"],
                         "Skrzynka odbiorcy jest pełna.")
        self.assertEqual(parse(bounce_mail("<ours@kompan>", status="5.4.4"))["zwrot"]["powod"],
                         "Serwer odbiorcy ją odrzucił.")
        self.assertTrue(parse(bounce_mail("<ours@kompan>", status="4.4.1", action="delayed"))["zwrot"]["opoznienie"])
        # Without the attached headers: the original from References
        self.assertEqual(parse(bounce_mail("<ours@kompan>", attach=False))["zwrot"]["message_id"], "<ours@kompan>")
        # An ordinary mail is no bounce
        self.assertIsNone(parse(mail())["zwrot"])
        # Nor is a report that the mail was delivered (or passed on)
        for action in ("delivered", "relayed", "expanded"):
            self.assertIsNone(parse(bounce_mail("<ours@kompan>", status="2.0.0", action=action))["zwrot"])
        self.assertIsNone(parse(bounce_mail("<ours@kompan>", status="2.0.0", action=""))["zwrot"])

    def test_a_delivery_report_does_not_mark_the_sent_one(self):
        self.correspondence.receive(bounce_mail("<ours@kompan>", status="2.0.0", action="delivered"))
        self.assertNotIn("nie_doszla", self.correspondence.get(self.sent["id"]))

    def test_the_sent_one_is_marked_and_the_bounce_told_simply(self):
        message = self.correspondence.receive(bounce_mail("<ours@kompan>"))
        self.assertEqual((message["osoba"], message["temat_id"]), ("Tomek", self.sent["temat_id"]))
        sent = self.correspondence.get(self.sent["id"])
        self.assertEqual(sent["nie_doszla"]["powod"], "Serwer odbiorcy uznał ją za spam albo ją zablokował.")
        [first] = pages(message)
        self.assertEqual(first, "Twoja wiadomość do: Tomek, 01.12, 18:40, nie doszła. Serwer odbiorcy uznał ją za "
                                "spam albo ją zablokował. Ta wiadomość: „Szukam studenta do nauki gry na gitarze.”")
        self.assertNotIn("Message rejected", first)  # the server's text is not read out
        self.assertIn("Nie doszła: Serwer odbiorcy", pages(sent)[0])
        # Announcements: not "Pisze Tomek"
        self.assertEqual(self.correspondence.announcements(False),
                         ["Twoja wiadomość do: Tomek nie doszła. Więcej w Kompanie."])
        self.assertEqual(announcement(["Poczta"], 1, message), "Twoja wiadomość do: Tomek nie doszła.")
        self.assertEqual(self.correspondence.announcements(True), ["W Kompanie czekają wiadomości od: Poczta."])

    def test_ask_someone_to_pass_it_on(self):
        # POPROŚ KOGOŚ O PRZEKAZANIE: a letter in Listy, to someone chosen, with the bounced text
        message = self.correspondence.receive(bounce_mail("<ours@kompan>"))
        box = self.kompan.mailbox
        view = box.start("nowe")
        self.assertEqual(view["opcje"], [FORWARD, AGAIN, LATER, NO_REPLY])
        view = box.answer(1)
        self.assertEqual(view["status"], ROZMOWA)
        session = self.kompan.session(view["rozmowa"])
        self.assertIsInstance(session, LetterSession)
        self.assertIsNone(session.reply_to)  # a new letter, not a reply to the mail server
        self.assertEqual(self.correspondence.get(message["id"])["stan"], CLOSED)
        self.assertEqual(session.view()["tekst"], WHO_ASK)  # who to ask is chosen
        choose(session, "Jurek")
        choose(session, THATS_ALL)  # no stage "what about": the AI starts
        first = opening(self.client)
        self.assertIn("Do: Jurek.\nSprawa: Prośba o przekazanie wiadomości, która nie doszła", first)
        self.assertIn("Wiadomość tej osoby do: Tomek nie doszła (Serwer odbiorcy uznał ją za spam", first)
        self.assertIn("«Szukam studenta do nauki gry na gitarze.»", first)
        # Browsing later: the same choice, no Odpisz
        box.start("lista")
        view = box.answer(2)  # Tomek - one topic: the bounce (the newest)
        self.assertIn(FORWARD, view["opcje"])
        self.assertNotIn(WRITE, view["opcje"])

    def test_only_delayed_the_sent_one_stays(self):
        message = self.correspondence.receive(bounce_mail("<ours@kompan>", status="4.4.1", action="delayed"))
        self.assertNotIn("nie_doszla", self.correspondence.get(self.sent["id"]))
        self.assertIn("jeszcze nie doszła. Poczta spróbuje wysłać ją jeszcze raz", pages(message)[0])
        self.assertEqual(self.kompan.mailbox.start("nowe")["opcje"], [AGAIN, LATER, NO_REPLY])

    def test_no_matching_sent_one_an_ordinary_automatic_mail(self):
        message = self.correspondence.receive(bounce_mail("<other@kompan>"))
        self.assertNotIn("zwrot", message)
        self.assertTrue(message["bez_odpowiedzi"])
        self.assertNotIn("nie_doszla", self.correspondence.get(self.sent["id"]))
        self.assertTrue(pages(message)[0].startswith("Pisze Mail Delivery Subsystem"))


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.kompan, _, _ = setup(said("Co odpowiesz?", "Przyjdę", "Nie"))
        self.old = app.state.kompan
        app.state.kompan = self.kompan
        self.api = TestClient(app)

    def tearDown(self):
        app.state.kompan = self.old

    def test_flow(self):
        health = self.api.get("/v1/kompan/health").json()
        self.assertEqual((health["poczta_nowe"], health["poczta_czeka"], health["poczta_jest"]), ([], 0, False))
        self.assertIn("mail_checked", health)
        self.assertIn("ai_error", health)
        self.kompan.correspondence.receive(mail())
        health = self.api.get("/v1/kompan/health").json()
        self.assertEqual((health["poczta_nowe"], health["poczta_czeka"], health["poczta_jest"]),
                         (["Mama"], 1, True))
        self.assertEqual(health["poczta_ogloszenie"]["text"], "Masz nową wiadomość. Pisze Mama.")
        self.assertEqual(health["poczta_przycisk"]["text"], "Wiadomości (1 nieprzeczytana wiadomość)")
        said_now = self.api.post("/v1/kompan/powiadomienia", json={"startup": False}).json()["say"]
        self.assertEqual(len(said_now), 1)
        self.api.post("/v1/kompan/poczta/pozniej")
        health = self.api.get("/v1/kompan/health").json()
        self.assertEqual(health["poczta_nowe"], [])
        # Put off for later: reminded at every entry, Później changes nothing
        self.assertEqual(health["poczta_ogloszenie"]["text"], "Czeka na Ciebie wiadomość od: Mama. Przeczytać?")
        # Not new any more: the button has no unread count (the announcement above reminds)
        self.assertEqual(health["poczta_przycisk"]["text"], "Wiadomości")
        self.api.post("/v1/kompan/poczta/pozniej")
        self.assertEqual(self.api.get("/v1/kompan/health").json()["poczta_czeka"], 1)
        view = self.api.post("/v1/kompan/poczta/start", json={"tryb": "nowe"}).json()
        self.assertEqual((view["status"], view["stale"], [o["numer"] for o in view["opcje"]]),
                         (POCZTA, [], [1, 2, 3, 4]))
        view = self.api.post("/v1/kompan/poczta/odpowiedz", json={"opcja": 1}).json()  # Odpowiedz
        self.assertEqual((view["status"], view["tekst"]), (PRZEKAZ, "Do: Mama.\n\nZgadza się?"))  # a letter
        view = self.api.post(f"/v1/kompan/rozmowy/{view['id']}/odpowiedz", json={"opcja": 1}).json()  # Tak
        self.assertEqual((view["status"], view["tekst"]), (PYTANIE, "Co odpowiesz?"))
        self.assertEqual(self.api.post("/v1/kompan/poczta/odpowiedz", json={"opcja": 1}).status_code, 409)


class MailButtonTest(unittest.TestCase):
    """The Wiadomości button says how many messages are unread, in Polish plural (#185)."""

    def test_plural(self):
        from kompan.skrzynka import mail_button
        self.assertEqual(mail_button(0), "Wiadomości")
        self.assertEqual(mail_button(1), "Wiadomości (1 nieprzeczytana wiadomość)")
        for n in (2, 4, 22, 104):
            self.assertEqual(mail_button(n), f"Wiadomości ({n} nieprzeczytane wiadomości)")
        for n in (5, 12, 14, 21, 25, 112):
            self.assertEqual(mail_button(n), f"Wiadomości ({n} nieprzeczytanych wiadomości)")


if __name__ == "__main__":
    unittest.main()
