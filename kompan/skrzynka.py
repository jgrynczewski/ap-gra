"""The screens of the correspondence (docs/kompan.md -> Poczta przychodząca).

Made by the code, without the AI, like the review of notes: AP only shows a
text and buttons and sends back the number of the chosen one.

- Reader: one message in parts that fit the screen; at the end the buttons
  for a new message (ODPOWIEDZ, PRZECZYTAJ JESZCZE RAZ, PÓŹNIEJ, NIE
  ODPOWIADAM) or for browsing (Wcześniejsza, ODPISZ Z KOMPANEM, ...).
- Mailbox: WIADOMOŚCI - the new ones one after another, or the list person ->
  topics -> messages. WRÓĆ goes one level up. First on the list of people:
  Napisz list (the skill Listy); a letter started here (also a reply) comes
  back to that list when it ends (ablelab-plany #174).
- A conversation of many people (ablelab-plany #89): its own entry in the
  list, read in order from the oldest unread message, a name before each,
  before it what was written before the user was added (from the quotes).
"""

from __future__ import annotations

import re
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from engine.screen import MAX_LINES, PARAGRAPH_GAP

from . import zalaczniki
from .poczta import (CLOSED, FROM, NEW, WAITING, Correspondence, ad_news, attachments_text, bounce_news, group_news,
                     mail_lines, names_and, parts, readable, writer)

ZONE = ZoneInfo("Europe/Warsaw")

NEXT = "Dalej"
REPLY, AGAIN, LATER, NO_REPLY = "Odpowiedz", "Przeczytaj jeszcze raz", "Później", "Nie odpowiadam"
EARLIER, WRITE, ENOUGH = "Wcześniejsza", "Odpisz z Kompanem", "Wystarczy"
MORE_PEOPLE, MORE_TOPICS = "Inne osoby", "Inne tematy"
PEOPLE_TEXT = "Wiadomości. Od kogo?"
LETTER_BUTTON = "Napisz list"  # a new letter; the same text (and recording) as on the entry screen
TOPICS_TEXT = "Tematy: {}."
NOTHING = "Nie masz jeszcze żadnych wiadomości."
ALL_READ = "To wszystkie nowe wiadomości."
CLOSED_TEXT = "Dobrze. Gdyby jednak trzeba było odpowiedzieć, znajdziesz ją w Wiadomościach, u: {}."
NEW_MARK = " (nowa)"
MACHINE = " To wiadomość automatyczna."
MACHINE_NO_REPLY = " To wiadomość automatyczna, nie da się na nią odpowiedzieć."
# A reply to the user's ad from someone not on the list (poczta.ad_reply)
NEW_PERSON = " To nowa osoba, nie ma jej na Twojej liście."
MAIL_BUTTON = "Wiadomości"
# A mail of the user that did not reach someone: instead of Odpowiedz
FORWARD = "Poproś kogoś o przekazanie"
BOUNCE_TEXT = " Ta wiadomość: „{1}”"
NOT_DELIVERED = " Nie doszła: {}"
READ = "Przeczytaj"
# Lists of people and topics (not generated anew each time): as many as AP shows
# on one screen (Assistive-Prototypes modules/kompan.py MAX_OPTIONS), with the
# fixed buttons. The 4-option limit is for AI answers, not for such lists.
LIST_OPTIONS = 7
# Recordings in a mail (zalaczniki.py): one screen each, then the usual end of the message
NEXT_RECORDING, LISTEN_AGAIN = "Następne nagranie", "Posłuchaj jeszcze raz"
RECORDINGS_END = "To wszystkie nagrania od: {}."

# Fixed texts recorded at the start of the service (rozmowa.INTERFACE)
TEXTS = {"dalej_poczta": NEXT, "odpowiedz": REPLY, "jeszcze_raz": AGAIN, "pozniej": LATER,
         "nie_odpowiadam": NO_REPLY, "wczesniejsza": EARLIER, "odpisz": WRITE, "wystarczy_poczta": ENOUGH,
         "inne_tematy": MORE_TOPICS, "wiadomosci": PEOPLE_TEXT, "brak_wiadomosci": NOTHING,
         "wszystkie_przeczytane": ALL_READ, "przeczytaj": READ, "wiadomosci_przycisk": MAIL_BUTTON,
         "popros_o_przekazanie": FORWARD, "nastepne_nagranie": NEXT_RECORDING,
         "posluchaj_jeszcze_raz": LISTEN_AGAIN}

# Statuses of the mailbox view (AP)
POCZTA, KONIEC, ROZMOWA = "poczta", "koniec", "rozmowa"


def announcement(names: list[str], count: int, bounce: dict | None = None, only: dict | None = None) -> str:
    """At the entry of Kompan: "Masz nową wiadomość. Pisze Mama." bounce - the
    only new message is a bounce: "Twoja wiadomość do: Tomek nie doszła."
    only - the only new message (a reply to an ad says so)."""
    if count == 1 and bounce:
        return bounce_news(bounce)
    if count == 1:
        return f"Masz nową wiadomość. Pisze {names[0]}{ad_news(only or {})}."
    if len(names) == 1:
        return f"Masz nowe wiadomości. Pisze {names[0]}."
    return f"Masz nowe wiadomości. Piszą: {', '.join(names)}."


def entry_news(correspondence: Correspondence, new: list[dict]) -> str:
    """At the entry of Kompan: a conversation of many people once, with all its
    new messages; the others as in announcement()."""
    groups = {m["temat_id"]: correspondence.group(m["temat_id"]) for m in new}
    said, rest = [], []
    for topic_id, names in groups.items():
        fresh = [m for m in new if m["temat_id"] == topic_id]
        if names:
            said.append(group_news(fresh[0]["temat"], names, len(fresh)))
        else:
            rest += fresh
    if rest:
        names = list(dict.fromkeys(writer(m) for m in rest))
        said.insert(0, announcement(names, len(rest), rest[0] if rest[0].get("zwrot") else None, rest[0]))
    return " ".join(said)


def mail_button(unread: int) -> str:
    """The Wiadomości button: "Wiadomości (2 nieprzeczytane wiadomości)", with
    the Polish plural; without unread (never opened) messages just "Wiadomości" (#185)."""
    if not unread:
        return MAIL_BUTTON
    if unread == 1:
        words = "nieprzeczytana wiadomość"
    elif unread % 10 in (2, 3, 4) and unread % 100 not in (12, 13, 14):
        words = "nieprzeczytane wiadomości"
    else:
        words = "nieprzeczytanych wiadomości"
    return f"{MAIL_BUTTON} ({unread} {words})"


def postponed_news(names: list[str], count: int) -> str:
    """Messages put off for later (no new ones): "Czeka na Ciebie wiadomość od: Piotr. Przeczytać?" """
    if count == 1:
        return f"Czeka na Ciebie wiadomość od: {names[0]}. Przeczytać?"
    return f"Czekają na Ciebie wiadomości od: {', '.join(names)}. Przeczytać?"


def when(iso: str) -> str:
    """15.11, 18:40 - fixed (not "today"), so the recording stays valid."""
    return f"{datetime.fromisoformat(iso).astimezone(ZONE):%d.%m, %H:%M}"


ALSO_GOT = " Dostali też: {}."
OTHERS_SHOWN = 3  # more: the first names and "i N inne osoby"


def people_count(count: int) -> str:
    """1 inna osoba, 3 inne osoby, 5 innych osób."""
    if count == 1:
        return "1 inna osoba"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f"{count} inne osoby"
    return f"{count} innych osób"


def names_short(names: list[str], shown: int = OTHERS_SHOWN) -> str:
    """ "Piotr, Ania" or, with many, "Piotr, Ania i 3 inne osoby"."""
    if len(names) <= shown:
        return ", ".join(names)
    return f"{', '.join(names[:shown - 1])} i {people_count(len(names) - shown + 1)}"


REMINDER = " To odpowiedź na Twoją wiadomość z {}: „{}”"
REMINDER_SENTENCES, REMINDER_LINES = 2, 3  # longer: only the first sentence (cut to the lines)


def reminder(original: dict, template: str = REMINDER) -> str:
    """ "To odpowiedź na Twoją wiadomość z 23.11: „Przyjedziesz w sobotę?”" - what
    the user wrote: whole when short, else the first sentence."""
    text = " ".join(readable(original["tresc"]).split())
    sentences = re.split(r"(?<=[.!?])\s+", text)
    if len(sentences) > REMINDER_SENTENCES or mail_lines(text) > REMINDER_LINES:
        text = sentences[0]
    if mail_lines(text) > REMINDER_LINES:
        words, text = text.split(), ""
        for word in words:
            if mail_lines(f"{text} {word}...") > REMINDER_LINES:
                break
            text = f"{text} {word}".strip()
        text += "..."
    day = f"{datetime.fromisoformat(original['czas']).astimezone(ZONE):%d.%m}"
    return template.format(day, text)


def short_header(message: dict) -> str:
    """In a conversation of many people: only who and when ("Pisze Tomek, 12.12, 10:05.")."""
    if message.get("zwrot") or message["kierunek"] != FROM:
        return header(message)
    machine = MACHINE if message.get("automat") and not message.get("bez_odpowiedzi") else ""
    return f"Pisze {message['osoba']}, {when(message['czas'])}.{machine}"


def header(message: dict) -> str:
    if message.get("zwrot"):
        # "Twoja wiadomość do: Tomek, 01.12, 18:40, nie doszła. Nie ma takiego adresu. Ta wiadomość: „…”"
        bounced = message["zwrot"]
        state = "jeszcze nie doszła" if bounced["opoznienie"] else "nie doszła"
        return (f"Twoja wiadomość do: {', '.join(bounced['do'])}, {when(bounced['czas'])}, {state}. "
                f"{bounced['powod']}{reminder(bounced, BOUNCE_TEXT)}")
    if message["kierunek"] == FROM:
        machine = MACHINE_NO_REPLY if message.get("bez_odpowiedzi") else MACHINE if message.get("automat") else ""
        replied = reminder(message["odpowiedz_na"]) if message.get("odpowiedz_na") else ""
        others = ALSO_GOT.format(names_short([o["imie"] for o in message["inni"]])) if message.get("inni") else ""
        new_person = NEW_PERSON if message.get("nowa_osoba") else ""
        return (f"Pisze {message['osoba']}, {when(message['czas'])}. Temat: {message['temat']}."
                f"{new_person}{others}{machine}{replied}")
    names = names_short([message["osoba"], *[o["imie"] for o in message.get("inni", [])]])
    failed = NOT_DELIVERED.format(message["nie_doszla"]["powod"]) if message.get("nie_doszla") else ""
    return f"Twoja wiadomość do: {names}, {when(message['czas'])}. Temat: {message['temat']}.{failed}"


LONGER = " To dłuższa wiadomość, {} części."
MAX_PARTS = 99  # for the room under the header: "99" is as long as a note gets
MIN_FIRST_LINES = 2  # less room under the header: the header alone on the first screen


def pages(message: dict, head: str | None = None, recordings: bool = True) -> list[str]:
    """The texts of all the screens of a message; head - instead of its header;
    recordings - its recordings are on the next screens (not in a conversation
    of many people: told as attachments)."""
    text = readable(message["tresc"])
    head = header(message) if head is None else head
    # The first part shares the screen with the header (counted with the longest note on parts)
    room = MAX_LINES - PARAGRAPH_GAP - mail_lines(head + LONGER.format(MAX_PARTS))
    if message.get("zwrot"):  # a bounce: only the header - the report of the mail server is not read out
        pieces = [""]
    elif room >= MIN_FIRST_LINES:
        pieces = parts(text, first=room)
    else:  # a long header (a reminder, the others): the header alone first
        pieces = [""] + parts(text)
    count = len([p for p in pieces if p])
    texts = []
    for i, piece in enumerate(pieces):
        text = piece
        if i == 0:
            first = head + (LONGER.format(count) if count > 1 else "")
            text = f"{first}\n\n{piece}" if piece else first
        if i == len(pieces) - 1 and message.get("zalaczniki"):
            text += "\n\n" + attachments_text(message["zalaczniki"], len(playable(message)) if recordings else 0)
        texts.append(text)
    return texts


def playable(message: dict) -> list[dict]:
    """The recordings of a message that can be played (made when it came)."""
    return [r for r in message.get("nagrania", []) if r.get("gotowe") is True and r.get("tekst")]


def recording_screens(message: dict) -> list[str]:
    """The texts of the screens with the recordings (their .wav - zalaczniki.prepare)."""
    return [r["tekst"] for r in playable(message)]


TOPIC_INTRO = "Rozmowa: {}. Piszą: {}."
HISTORY_INTRO = "Zanim Cię dołączono:"


def quoted_when(iso: str | None) -> str:
    """The time from a quote (the sender's own, no zone): "12.12, 10:05" or "12.12"."""
    try:
        moment = datetime.fromisoformat(iso or "")
    except ValueError:
        return ""
    return f"{moment:%d.%m, %H:%M}" if "T" in (iso or "") else f"{moment:%d.%m}"


def thread_pages(topic: str, names: list[str], messages: list[dict], history: list[dict]) -> list[str]:
    """The screens of a conversation of many people, in order: the topic and
    the people, what was before the user was added (history), then each
    message with the name of who writes."""
    intro = TOPIC_INTRO.format(topic, names_and(names))
    screens = []
    if history:
        said = [f"{e['kto']}{', ' + quoted_when(e['kiedy']) if quoted_when(e['kiedy']) else ''}: "
                f"{' '.join(readable(e['tresc']).split())}" for e in history]
        screens += parts("\n\n".join([f"{intro} {HISTORY_INTRO}", *said]))
    for i, message in enumerate(messages):
        head = short_header(message)
        screens += pages(message, f"{intro} {head}" if i == 0 and not history else head, recordings=False)
    return screens


def page_of(items: list[str], page: int, last: list[str], more: str, first: list[str] | None = None) -> list[str]:
    """Options with paging: everything if it fits, else as many as fit + "more";
    first - before them on every page."""
    first = first or []
    room = LIST_OPTIONS - len(last) - len(first)
    if len(items) <= room:
        return first + items + last
    per = room - 1
    count = -(-len(items) // per)
    start = page % count * per
    return first + items[start:start + per] + [more] + last


class Reader:
    """One message on screens. mode: "nowa" (a received message to deal
    with) or "lista" (browsing; earlier - an older message in the topic)."""

    def __init__(self, message: dict, mode: str, earlier: bool = False, screens: list[str] | None = None):
        self.message = message
        self.mode = mode
        self.earlier = earlier
        self.screens = screens  # a conversation of many people: its screens (message - its last one)
        self.part = 0
        self.again = False  # "Posłuchaj jeszcze raz": the same recording as another screen (AP plays it again)

    def screen(self) -> tuple[str, list[str]]:
        texts = self.screens or pages(self.message)
        # Recordings (one message only): a screen each, then the end with the usual choices
        recordings = [] if self.screens else recording_screens(self.message)
        if recordings:
            texts = [*texts, *recordings, RECORDINGS_END.format(writer(self.message))]
        self.part = min(self.part, len(texts) - 1)  # the conversation got shorter meanwhile
        text = texts[self.part]
        first_recording = len(texts) - len(recordings) - 1
        if recordings and first_recording <= self.part < len(texts) - 1:
            again = text + zalaczniki.AGAIN_MARK if self.again else text
            last = self.part == len(texts) - 2
            return again, [LISTEN_AGAIN, NEXT] if last else [NEXT_RECORDING, LISTEN_AGAIN]
        if self.part < len(texts) - 1:
            return text, [NEXT]
        # From an address nobody reads (no-reply): no Odpowiedz - it would reach nobody;
        # a bounce: asking someone close to pass the message on instead
        bounced = self.message.get("zwrot") or {}
        reply = ([FORWARD] if bounced and not bounced["opoznienie"] else []) or (
            [] if self.message.get("bez_odpowiedzi") else [REPLY if self.mode == "nowa" else WRITE])
        if self.mode == "nowa":
            return text, reply + [AGAIN, LATER, NO_REPLY]
        return text, ([EARLIER] if self.earlier else []) + reply + [AGAIN, ENOUGH]

    def choose(self, chosen: str) -> str | None:
        """Handles Dalej and Przeczytaj jeszcze raz; other choices are returned
        for the caller, None - nothing for the caller to do."""
        if chosen in (NEXT, NEXT_RECORDING):
            self.part += 1
            self.again = False
            return None
        if chosen == LISTEN_AGAIN:
            self.again = not self.again
            return None
        if chosen == AGAIN:
            self.part = 0
            self.again = False
            return None
        return chosen


def open_group(correspondence: Correspondence, topic_id: str) -> None:
    """A conversation of many people is opened: its new messages are seen."""
    for message in correspondence.thread(topic_id):
        if message["kierunek"] == FROM and message["stan"] == NEW:
            correspondence.update(message["id"], stan=WAITING, ogloszona=True, w_rozmowie=True)


def reader_for(correspondence: Correspondence, message: dict, mode: str, earlier: bool = False) -> Reader:
    """A message on screens; in a conversation of many people - the whole
    conversation in order from the oldest message still waiting (all of it,
    when none waits), the history only when it starts from the beginning.
    Its message (what a reply answers) is the last received one."""
    topic_id = message["temat_id"]
    names = correspondence.group(topic_id)
    if not names:
        return Reader(message, mode, earlier)
    thread = correspondence.thread(topic_id)
    waiting = [i for i, m in enumerate(thread) if m["kierunek"] == FROM and m["stan"] in (NEW, WAITING)]
    start = waiting[0] if waiting else 0
    history = correspondence.missing_history(topic_id) if start == 0 else []
    last = next((m for m in reversed(thread) if m["kierunek"] == FROM and not m.get("zwrot")), message)
    return Reader(last, mode, screens=thread_pages(thread[-1]["temat"], names, thread[start:], history))


class Mailbox:
    """WIADOMOŚCI in AP. One at a time (one user); kept in memory - AP starts
    it again after a restart."""

    def __init__(self, correspondence: Correspondence, reply, write=None):
        self.correspondence = correspondence
        self.reply = reply  # reply(message) -> a new conversation answering it
        self.write = write  # write() -> a new letter (Napisz list); None - no such button
        self._lock = threading.RLock()
        self.state: dict = {}
        self.reader: Reader | None = None
        self.result: dict = {}  # "koniec" / "rozmowa" - the mailbox is left

    # --- start ---------------------------------------------------------------

    def start(self, mode: str) -> dict:
        """mode "nowe": the waiting messages one after another; "lista": the people."""
        with self._lock:
            self.result = {}
            self.reader = None
            waiting = [m["id"] for m in self.correspondence.waiting()]
            if mode == "nowe" and waiting:
                self.state = {"ekran": "kolejka", "kolejka": waiting}
                self._open_queue()
            else:
                self.state = {"ekran": "osoby", "strona": 0}
                if not self.correspondence.people_list() and self.write is None:
                    self.result = {"status": KONIEC, "tekst": NOTHING}
            return self.view()

    def letter_ended(self, text: str) -> dict:
        """A letter started here ended (sent, not written, put away): its last
        text with Dalej ("" - none), then the list of people."""
        with self._lock:
            self.result = {}
            self.reader = None
            self.state = {"ekran": "po_liscie", "info": text} if text else {"ekran": "osoby", "strona": 0}
            return self.view()

    def later_all(self) -> None:
        """PÓŹNIEJ on the announcement at the entry: the new ones become waiting."""
        for message in self.correspondence.new():
            self.correspondence.update(message["id"], stan=WAITING)

    def _open_queue(self) -> None:
        queue = self.state["kolejka"]
        if not queue:
            self.result = {"status": KONIEC, "tekst": ALL_READ}
            return
        message = self.correspondence.get(queue[0])
        if self.correspondence.group(message["temat_id"]):
            open_group(self.correspondence, message["temat_id"])
        elif message["stan"] == NEW:
            message = self.correspondence.update(message["id"], stan=WAITING, ogloszona=True, w_rozmowie=True)
        self.reader = reader_for(self.correspondence, message, "nowa")

    # --- screens -------------------------------------------------------------

    def _people(self) -> list[dict]:
        return self.correspondence.people_list()

    def _person_label(self, entry: dict) -> str:
        return entry["osoba"] + (NEW_MARK if entry["nowe"] else "")

    def _topic_label(self, entry: dict) -> str:
        return entry["temat"] + (NEW_MARK if entry["nowe"] else "")

    def _screen(self) -> tuple[str, list[str]]:
        screen = self.state["ekran"]
        if screen in ("kolejka", "wiadomosc"):
            return self.reader.screen()
        if screen in ("info", "po_liscie"):
            return self.state["info"], [NEXT]
        if screen == "osoby":
            labels = [self._person_label(e) for e in self._people()]
            first = [LETTER_BUTTON] if self.write is not None else []
            # Nobody yet (only Napisz list): said so instead of the question
            return (PEOPLE_TEXT if labels else NOTHING,
                    page_of(labels, self.state["strona"], [ENOUGH], MORE_PEOPLE, first))
        labels = [self._topic_label(e) for e in self.correspondence.topics(self.state["osoba"])]
        return TOPICS_TEXT.format(self.state["osoba"]), page_of(labels, self.state["strona"], [ENOUGH],
                                                                 MORE_TOPICS)

    def texts(self) -> list[str]:
        """What may be shown now - for the recordings."""
        with self._lock:
            if self.result:
                return [self.result.get("tekst", "")]
            text, options = self._screen()
            return [text, *options]

    def view(self) -> dict:
        with self._lock:
            if self.result:
                return dict(self.result)
            text, options = self._screen()
            return {"status": POCZTA, "tekst": text, "opcje": options, "mozna_wrocic": self.can_go_back()}

    def can_go_back(self) -> bool:
        return self.state.get("ekran") in ("tematy", "wiadomosc")

    # --- choices -------------------------------------------------------------

    def answer(self, number: int) -> dict:
        with self._lock:
            if self.result:
                raise ValueError("Skrzynka jest zamknięta.")
            _, options = self._screen()
            if not 1 <= number <= len(options):
                raise ValueError(f"Nie ma opcji {number}.")
            chosen = options[number - 1]
            self.correspondence.log.write("poczta_wybor", ekran=self.state["ekran"], tekst=chosen)
            screen = self.state["ekran"]
            if chosen == ENOUGH:
                self.result = {"status": KONIEC, "tekst": ""}
            elif screen in ("kolejka", "wiadomosc"):
                self._message_choice(self.reader.choose(chosen))
            elif screen == "info":
                self.state["ekran"] = "kolejka"
                self._open_queue()
            elif screen == "po_liscie":
                self.state = {"ekran": "osoby", "strona": 0}
            elif chosen in (MORE_PEOPLE, MORE_TOPICS):
                self.state["strona"] += 1
            elif screen == "osoby" and chosen == LETTER_BUTTON and self.write is not None:
                self.result = {"status": ROZMOWA, "rozmowa": self.write().id}
            elif screen == "osoby":
                entry = {self._person_label(e): e for e in self._people()}.get(chosen)
                if entry and entry.get("temat_id"):  # a conversation of many people
                    self._open_group(entry["temat_id"])
                elif entry:  # None - the list changed meanwhile (a new mail): show it again
                    self._open_person(entry["osoba"])
            else:  # a topic
                topic = {self._topic_label(e): e["temat_id"]
                         for e in self.correspondence.topics(self.state["osoba"])}.get(chosen)
                if topic:
                    self._open_topic(topic, 0)
            return self.view()

    def _open_person(self, person: str) -> None:
        topics = self.correspondence.topics(person)
        self.state.update(ekran="tematy", osoba=person, strona=0)
        if len(topics) == 1:  # one topic - straight to it
            self._open_topic(topics[0]["temat_id"], 0)

    def _open_group(self, topic_id: str) -> None:
        open_group(self.correspondence, topic_id)
        self.state.update(ekran="wiadomosc", temat_id=topic_id, i=0, osoba=None)
        self.reader = reader_for(self.correspondence, self.correspondence.thread(topic_id)[-1], "lista")

    def _open_topic(self, topic_id: str, index: int) -> None:
        messages = self.correspondence.topic(topic_id)
        message = messages[index]
        if message["kierunek"] == FROM and message["stan"] == NEW:
            message = self.correspondence.update(message["id"], stan=WAITING, ogloszona=True, w_rozmowie=True)
        self.state.update(ekran="wiadomosc", temat_id=topic_id, i=index)
        self.reader = Reader(message, "lista", earlier=index < len(messages) - 1)

    def _message_choice(self, chosen: str | None) -> None:
        if chosen is None:
            return
        message = self.reader.message
        if chosen == EARLIER:
            self._open_topic(self.state["temat_id"], self.state["i"] + 1)
        elif chosen in (REPLY, WRITE, FORWARD):
            conversation = self.reply(message)
            self.result = {"status": ROZMOWA, "rozmowa": conversation.id}
        elif chosen in (LATER, NO_REPLY):
            group = self.reader.screens is not None
            if chosen == NO_REPLY:
                if group:
                    self.correspondence.close_waiting(message["temat_id"])
                else:
                    self.correspondence.update(message["id"], stan=CLOSED)
                self.correspondence.log.write("nie_odpowiadam", id=message["id"])
            # A conversation of many people: all its messages at once
            self.state["kolejka"] = [i for i in self.state["kolejka"][1:]
                                     if not group or (self.correspondence.get(i) or {}).get("temat_id")
                                     != message["temat_id"]]
            if chosen == NO_REPLY:
                where = names_and(self.correspondence.group(message["temat_id"])) if group else message["osoba"]
                self.state.update(ekran="info", info=CLOSED_TEXT.format(where))
            else:
                self._open_queue()

    def back(self) -> dict:
        """WRÓĆ: a message -> its topics (or the people, with one topic), topics -> people."""
        with self._lock:
            if not self.can_go_back():
                raise ValueError("Nie ma do czego wrócić.")
            if (self.state["ekran"] == "wiadomosc" and self.state.get("osoba")
                    and len(self.correspondence.topics(self.state["osoba"])) > 1):
                self.state.update(ekran="tematy", strona=0)
            else:
                self.state.update(ekran="osoby", strona=0)
            self.reader = None
            return self.view()
