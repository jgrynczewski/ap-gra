"""The skill Wiersze (kompan/skills/poems.py, ablelab-plany #168) with a fake AI:
its own model, costs and limit, the entries from the "Wiersze" board and from
the conversation, and the way back. No internet, no key, no cost."""

import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_kompan import SAVED_POEM, said, texts  # noqa: E402  (sets the environment of the tests)
from test_kreator import FakeClient  # noqa: E402
from test_listy import ONE_USD, choose, setup, told  # noqa: E402

from kompan.koszty import CONVERSATION  # noqa: E402
from kompan.rozmowa import (DONT_SAVE, FIX, LIMIT, NEXT, PYTANIE, SAVE, ZAPIS, Kompan)  # noqa: E402
from kompan.rozmowa import PROMPT as CONVERSATION_PROMPT  # noqa: E402
from kompan.skills.poems import (DEFAULT_LIMIT_USD, DEFAULT_MODEL, DESCRIPTION, END, OFFER, POEMS,  # noqa: E402
                                 PROMPT, PoemSession)
from kreator.ai import AI  # noqa: E402

try:
    from fastapi.testclient import TestClient

    from kompan.app import app
except ImportError:
    TestClient = None

# The conversation proposes a poem (field "skill"): only what it is about
SENTENCES = "Deszcz za oknem, a ja spokojnie patrzę."
CHAT = said("Ale leje. Lubisz taki deszcz?", "Lubię", "Nie bardzo", title="Deszcz",
            skill=(POEMS, [], "", SENTENCES))
WRITING = said("O czym ma być pierwszy wers?", "O szybie", "O parapecie", title="Ulewa")
READY = said("Coś jeszcze?", "Nie", "Tak", title="Ulewa", save=SAVED_POEM)
AFTER = said("To co teraz?", "Pogadajmy o filmie", "Nic", title="Co teraz")


def conversation_poem(*after):
    kompan, client, _ = setup(CHAT, *after)
    return kompan, client, kompan.new()


class OwnModelTest(unittest.TestCase):
    def test_opus_and_its_own_costs_by_default(self):
        kompan, client, _ = setup(WRITING)
        session = kompan.new_poem()
        self.assertIsInstance(session, PoemSession)
        self.assertEqual(client.calls[0]["model"], DEFAULT_MODEL)
        self.assertEqual(kompan.skills.get(POEMS).settings.limit_usd, DEFAULT_LIMIT_USD)
        self.assertEqual([e["skill"] for e in kompan.costs.log.entries()], [POEMS])
        self.assertEqual(client.calls[0]["system"][0]["text"][:60], PROMPT[:60])

    def test_its_own_schema_without_the_conversations_fields(self):
        kompan, client, _ = setup(WRITING)
        kompan.new_poem()
        fields = set(client.calls[0]["output_config"]["format"]["schema"]["properties"])
        self.assertEqual(fields, {"wypowiedz", "opcje", "tytul_rozmowy", "wiersz"})

    def test_the_conversation_writes_no_poems(self):
        kompan, client, _ = setup(said("Cześć.", "A", "B", save=SAVED_POEM))
        conversation = kompan.new()
        self.assertEqual(conversation.status, PYTANIE)  # a poem from the conversation's AI is ignored
        self.assertNotIn("wiersz", client.calls[0]["output_config"]["format"]["schema"]["properties"])
        self.assertNotIn("## Zapisywanie wierszy", CONVERSATION_PROMPT)

    def test_the_prompt_gives_no_style(self):
        """Owner 2026-12-27: no earlier poems as a model, no direction either way."""
        for steering in ("odważn", "nowatorsk", "nowych form", "klasyczn", "Staff"):
            self.assertNotIn(steering, PROMPT)


class LimitsTest(unittest.TestCase):
    def test_the_skills_own_limit_stops_only_poems(self):
        kompan, client, _ = setup(said("Cześć.", "A", "B"), wiersze=1.0)
        kompan.costs.add(DEFAULT_MODEL, ONE_USD, POEMS)
        self.assertEqual(kompan.new_poem().view()["status"], LIMIT)
        self.assertEqual(client.calls, [])
        self.assertEqual(kompan.new().view()["status"], PYTANIE)  # the conversation goes on

    def test_the_shared_limit_stops_poems(self):
        kompan, client, _ = setup(limit=1.0)
        kompan.costs.add(DEFAULT_MODEL, ONE_USD, CONVERSATION)
        self.assertEqual(kompan.new_poem().view()["status"], LIMIT)
        self.assertEqual(client.calls, [])


class FromTheBoardTest(unittest.TestCase):
    def test_new_poem_saved_and_the_session_ends(self):
        kompan, client, _ = setup(READY, AFTER)
        session = kompan.new_poem()
        self.assertIn("chce napisać nowy wiersz", client.calls[0]["messages"][0]["content"][0]["text"])
        self.assertEqual(texts(session.view()["opcje"]), [SAVE, FIX, DONT_SAVE])
        session.answer(1)  # Zapisz
        session.answer(1)  # Dalej: one session, one poem - AP goes to the entry screen
        self.assertEqual((session.status, session.view()["status"], len(client.calls)), (END, "koniec", 1))
        self.assertIsNone(kompan.latest())  # nothing to go back to
        [poem] = kompan.poems.all()
        self.assertEqual((poem["tytul"], poem["rozmowa"]), (SAVED_POEM[0], session.id))

    def test_fixing_gets_only_that_poem(self):
        kompan, client, _ = setup(WRITING)
        poem, _ = kompan.poems.save(*SAVED_POEM, "inna-rozmowa")
        kompan.poems.save("Inny", "Wers jeden\nwers drugi", "inna-rozmowa")
        session = kompan.fix_poem(poem["id"])
        opening = client.calls[0]["messages"][0]["content"][0]["text"]
        self.assertIn(SAVED_POEM[1], opening)
        self.assertNotIn("Wers jeden", opening)
        self.assertEqual(session.fixing, poem["id"])

    def test_found_by_its_id_after_a_restart(self):
        kompan, _, _ = setup(READY)
        session = kompan.new_poem()
        kompan.poem_skill._sessions.clear()
        again = kompan.session(session.id)
        self.assertIsInstance(again, PoemSession)
        self.assertEqual(again.status, ZAPIS)


class GoingBackTest(unittest.TestCase):
    """WRÓĆ DO ROZMOWY: a poem from the board was a conversation before #168 - it still can be gone back to."""

    def test_a_poem_from_the_board_is_the_latest_when_newer(self):
        ids = (f"20261227-1000{n:02d}-0000" for n in range(10))  # one after another, not in the same second
        kompan, _, _ = setup(AFTER, WRITING, AFTER)
        with mock.patch("kompan.rozmowa.new_id", lambda: next(ids)), \
                mock.patch("kompan.skills.poems.new_id", lambda: next(ids)):
            self._newer(kompan)

    def _newer(self, kompan):
        kompan.new()
        poem = kompan.new_poem()
        self.assertIs(kompan.latest(), poem)
        later = kompan.new()
        self.assertIs(kompan.latest(), later)

    def test_a_poem_from_a_conversation_is_not(self):
        kompan, _, conversation = conversation_poem(WRITING)
        choose(conversation, OFFER)
        self.assertIs(kompan.latest(), conversation)  # its active() is the poem until it ends

    def test_a_poem_stopped_by_the_limit_is_not_carried_into_a_new_conversation(self):
        kompan, _, _ = setup(said("Cześć.", "A", "B"), wiersze=1.0)
        kompan.costs.add(DEFAULT_MODEL, ONE_USD, POEMS)
        kompan.new_poem()
        self.assertEqual(kompan.interrupted(), "")


class FromConversationTest(unittest.TestCase):
    """Rozmowa -> Wiersze -> back to the same place."""

    def test_the_proposal_is_one_more_answer(self):
        kompan, client, conversation = conversation_poem()
        self.assertEqual(texts(conversation.view()["opcje"]), ["Lubię", "Nie bardzo", OFFER])
        self.assertIn(f"- wiersze: {DESCRIPTION} Odpowiedź do wyboru: „{OFFER}”.",
                      client.calls[0]["system"][1]["text"])

    def test_a_second_write_a_poem_answer_from_the_ai_is_sent_back(self):
        twice = said("Ale leje.", "Napiszmy wiersz o deszczu", "Nie teraz", title="Deszcz",
                     skill=(POEMS, [], "", SENTENCES))
        kompan, client, _ = setup(twice, CHAT)
        kompan.new()
        self.assertIn("„Napiszmy wiersz o deszczu” to drugie „Napiszmy o tym wiersz”", told(client))

    def test_without_sentences_it_is_sent_back(self):
        empty = said("Ale leje.", "Lubię", "Nie", title="Deszcz", skill=(POEMS, [], "", ""))
        kompan, client, _ = setup(empty, CHAT)
        kompan.new()
        self.assertIn("pole skill.sentences", told(client))

    def test_saved_and_back_to_the_conversation(self):
        kompan, client, conversation = conversation_poem(READY, AFTER)
        choose(conversation, OFFER)
        session = conversation.active()
        self.assertIsInstance(session, PoemSession)
        opening = told(client)
        self.assertIn(f"«{SENTENCES}»", opening)
        self.assertNotIn("Ale leje", opening)  # only the sentences, not the conversation
        self.assertEqual(client.calls[1]["model"], DEFAULT_MODEL)
        choose(session, SAVE)
        view = choose(session, NEXT)  # Dalej after "Zapisałem..."
        self.assertEqual(session.status, END)
        self.assertIn(f"Wybór: {OFFER} (Wiersz „{SAVED_POEM[0]}” zapisany.)", told(client))
        self.assertEqual((view["id"], view["tekst"]), (conversation.id, AFTER["wypowiedz"]))
        self.assertIs(conversation.active(), conversation)
        self.assertEqual(client.calls[2]["model"], kompan.ai.model)  # the conversation's own model again
        self.assertEqual([e["skill"] for e in kompan.costs.log.entries()], [CONVERSATION, POEMS, CONVERSATION])

    def test_not_saved_goes_back_too(self):
        kompan, client, conversation = conversation_poem(READY, AFTER)
        choose(conversation, OFFER)
        view = choose(conversation.active(), DONT_SAVE)
        self.assertEqual((view["id"], view["tekst"]), (conversation.id, AFTER["wypowiedz"]))
        self.assertIn(f"Wybór: {OFFER} (Wiersz nie został zapisany.)", told(client))
        self.assertEqual(kompan.poems.all(), [])

    def test_wroc_on_the_first_question_goes_back_without_a_poem(self):
        kompan, client, conversation = conversation_poem(WRITING, AFTER)
        choose(conversation, OFFER)
        session = conversation.active()
        self.assertTrue(session.view()["mozna_wrocic"])
        session.back()
        self.assertEqual(session.status, END)
        view = session.view()
        self.assertEqual((view["id"], view["tekst"], len(client.calls)), (conversation.id, CHAT["wypowiedz"], 2))
        self.assertIs(conversation.active(), conversation)
        choose(conversation, "Lubię")
        self.assertIn("(Wiersz nie został zapisany.)", told(client))

    def test_not_offered_once_its_limit_is_used_up(self):
        kompan, client, _ = setup(CHAT, AFTER, wiersze=1.0)
        self.assertIn(POEMS, kompan.offered_skills())
        kompan.costs.add(DEFAULT_MODEL, ONE_USD, POEMS)
        self.assertNotIn(POEMS, kompan.offered_skills())
        kompan.new()  # the AI proposes it anyway: corrected
        self.assertIn("pole skill.name: teraz tylko listy albo puste", told(client))

    def test_a_poem_answer_of_the_ais_own_without_the_skill_is_sent_back(self):
        own = said("Ale leje.", "Napiszmy wiersz o deszczu", "Nie teraz", title="Deszcz")
        kompan, client, _ = setup(own, AFTER)
        kompan.new()
        self.assertIn("„Napiszmy wiersz o deszczu” to pisanie, którego w rozmowie nie ma", told(client))


class OldPoemConversationTest(unittest.TestCase):
    """A conversation writing a poem from before the update (old NAPISZ WIERSZ): its poem can still be saved."""

    def test_keeps_the_field_and_the_rules(self):
        kompan, client, _ = setup(READY)
        conversation = kompan.new(opening="Ta osoba chce napisać nowy wiersz. Zapytaj krótko, o czym ma być.")
        self.assertIn("wiersz", client.calls[0]["output_config"]["format"]["schema"]["properties"])
        self.assertIn("zaproponuj zapisanie go w polu wiersz", told(client))
        self.assertEqual(conversation.status, ZAPIS)

    def test_a_fixing_conversation_too(self):
        kompan, client, _ = setup(READY)
        conversation = kompan.new()
        self.assertEqual(conversation.status, PYTANIE)  # a usual conversation: no poems
        conversation.fixing = "w1"
        self.assertTrue(conversation._old_poem())


    def test_napisz_wiersz_with_a_note_after_the_opening(self):
        kompan, client, _ = setup(READY)
        kompan.new(opening="Ta osoba chce napisać nowy wiersz. Zapytaj krótko, o czym ma być. "
                           "(Wciąż nie udało się wysłać wiadomości do Ani.)")
        self.assertIn("wiersz", client.calls[0]["output_config"]["format"]["schema"]["properties"])

    def test_still_a_poem_conversation_after_popraw(self):
        kompan, client, _ = setup(READY, WRITING)
        conversation = kompan.new()
        conversation.poem = {"tytul": "Ulewa", "tekst": "Deszcz"}  # a poem waiting at the update
        self.assertTrue(conversation._old_poem())
        conversation.poem = None  # Popraw
        self.assertTrue(conversation._old_poem())
        conversation._save()
        kompan._conversations.clear()  # a restart
        self.assertTrue(kompan.get(conversation.id).old_poem)

    def test_its_own_poem_answers_are_not_sent_back(self):
        own = said("Ulewa.", "Napiszmy wiersz o deszczu", "Nie teraz", title="Ulewa")
        kompan, client, _ = setup(own)
        conversation = kompan.new(opening="Ta osoba chce napisać nowy wiersz. Zapytaj krótko, o czym ma być.")
        self.assertEqual(conversation.status, PYTANIE)
        self.assertNotIn("to pisanie, którego", told(client))


class OwnWritingTest(unittest.TestCase):
    def test_a_poem_answer_while_poems_are_closed_is_sent_back_without_the_skill(self):
        own = said("Ale leje.", "Napiszmy wiersz o deszczu", "Nie teraz", title="Deszcz")
        kompan, client, _ = setup(own, AFTER, wiersze=1.0)
        kompan.costs.add(DEFAULT_MODEL, ONE_USD, POEMS)
        kompan.new()
        self.assertIn("„Napiszmy wiersz o deszczu” to pisanie, którego teraz nie ma", told(client))

    def test_the_letter_pattern_only_for_writing_a_letter(self):
        from kompan.rozmowa import WRITE_LETTER
        for text in ("Napiszmy list do Ani", "Napisz maila do Ewy", "Wyślę list", "Piszmy list do Ani",
                     "Wyślesz maila?", "Napisz, proszę, list do Ani", "Chcesz wysłać maila?"):
            self.assertTrue(WRITE_LETTER.search(text), text)
        for text in ("Wysłuchajmy wiadomości z radia", "Napiszmy coś o listopadzie", "Wyślij wiadomość do Kuby",
                     "Wysłuchaj listy przebojów", "Opowiedz o liście z dzieciństwa", "Co Ania pisze w mailu?",
                     "Sprawdź, czy mail został wysłany", "Nie mail, napiszmy wiersz", "Mail? Nie, napiszmy wiersz",
                     "Może Ania napisze maila wieczorem?", "Ania chciała wysłać list?", "Ania może napisać list",
                     "Kuba nie może wysłać maila", "czy ona może napisać list"):
            self.assertFalse(WRITE_LETTER.search(text), text)

    def test_the_poem_pattern_only_for_writing_a_poem(self):
        from kompan.skills.poems import OWN_OFFER
        for text in ("Napiszmy wiersz o deszczu", "Napiszę wiersz jeszcze raz", "Chcesz napisać wiersz?",
                     "Napiszmy o tym razem krótki wiersz"):
            self.assertTrue(OWN_OFFER.search(text), text)
        for text in ("Co Ania pisze o wierszach?", "Wiersz? Nie, napiszmy list", "Lubię wiersze",
                     "Wyślijmy ten wiersz też Oli?", "Wysłać wiersz Mamie?", "Ola napisze wiersz na urodziny"):
            self.assertFalse(OWN_OFFER.search(text), text)


@unittest.skipIf(TestClient is None, "fastapi not installed")
class ApiTest(unittest.TestCase):
    def test_the_board_starts_the_skill(self):
        kompan = Kompan(Path(tempfile.mkdtemp()), AI(client=FakeClient(WRITING, WRITING)),
                        run=lambda work: work())
        old = app.state.kompan
        app.state.kompan = kompan
        try:
            api = TestClient(app)
            new = api.post("/v1/kompan/rozmowy", json={"wiersz": "nowy"}).json()
            self.assertIsInstance(kompan.session(new["id"]), PoemSession)
            self.assertEqual(api.get(f"/v1/kompan/rozmowy/{new['id']}").json()["tekst"], WRITING["wypowiedz"])
            poem, _ = kompan.poems.save(*SAVED_POEM, "inna-rozmowa")
            fix = api.post("/v1/kompan/rozmowy", json={"wiersz": poem["id"]}).json()
            self.assertIsInstance(kompan.session(fix["id"]), PoemSession)
            self.assertIn("wiersze_napisz_o_tym", api.get("/v1/kompan/health").json()["interface"])
        finally:
            app.state.kompan = old


if __name__ == "__main__":
    unittest.main()
