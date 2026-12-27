"""The skill Gry (kompan/skills/games.py, ablelab-plany #170) with a fake AI
and a fake creator: its own model, costs and limit, the creator's limit, the
idea handed to the creator, and the way back to the conversation. No internet,
no key, no cost."""

import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_kompan import said, texts  # noqa: E402  (sets the environment of the tests)
from test_kreator import FakeClient  # noqa: E402
from test_listy import choose, setup, told  # noqa: E402

from kompan.koszty import CONVERSATION  # noqa: E402
from kompan.rozmowa import INNE_PROPOZYCJE, NEXT, PRZEKAZ, PYTANIE, Kompan  # noqa: E402
from kompan.skills import games  # noqa: E402
from kompan.skills.games import (BACK_TO_IDEA, DEFAULT_LIMIT_USD, DEFAULT_MODEL, GAMES, INNY_POMYSL,  # noqa: E402
                                 MAKING, NO_KREATOR, NOT_PASSED, OFFER, PROMPT, RETRY, ROZPOCZNIJ, GameSession,
                                 Kreator)
from kompan.skills.session import END  # noqa: E402
from kreator.ai import AI  # noqa: E402

try:
    from fastapi.testclient import TestClient

    from kompan.app import app
except ImportError:
    TestClient = None

LIMIT_TEXT = "Dzisiejsza gra już powstała. Następną stworzymy jutro."
IDEA = ("Dwa światełka", "Jesteś małym robotem zagubionym w kosmosie. Szukasz drogi do domu.")


def game(text, *options, title="Robot w kosmosie", idea=("", "")):
    return {"wypowiedz": text, "opcje": list(options), "tytul_rozmowy": title,
            "gra": dict(zip(("tytul", "streszczenie"), idea))}


QUESTION = game("Jaka ma być ta gra?", "Kosmiczna przygoda", "Tajemnica w zamku")
READY = game("Mam pomysł na grę.", idea=IDEA)
OTHER = game("Mam inny pomysł.", idea=("Zamek w chmurach", "Jesteś rycerzem w zamku w chmurach."))
SENTENCES = "Lubię historie o kosmosie i robotach."
CHAT = said("Oglądałeś film o kosmosie?", "Tak", "Nie", title="Kosmos", skill=(GAMES, [], "", SENTENCES))
PLAIN = said("Oglądałeś film o kosmosie?", "Tak", "Nie", title="Kosmos")
AFTER = said("To co teraz?", "Pogadajmy o filmie", "Nic", title="Co teraz")


class FakeKreator:
    def __init__(self, allowed=True, text="", results=("ok",)):
        self.allowed, self.text = allowed, text
        self.results = list(results)
        self.orders = []
        self.asked = 0

    def limit(self):
        self.asked += 1
        return self.allowed, "" if self.allowed else self.text

    def order(self, task_id, idea):
        self.orders.append((task_id, idea))
        result = self.results.pop(0) if self.results else "ok"
        return result, LIMIT_TEXT if result == "limit" else ""


def with_kreator(*answers, kreator=None, **limits):
    kompan, client, _ = setup(*answers, **limits)
    kompan.game_skill.kreator = kreator or FakeKreator()
    return kompan, client, kompan.game_skill.kreator


class OwnModelTest(unittest.TestCase):
    def test_opus_its_own_schema_and_costs(self):
        kompan, client, _ = with_kreator(QUESTION)
        session = kompan.game_skill.start()
        self.assertIsInstance(session, GameSession)
        self.assertEqual(client.calls[0]["model"], DEFAULT_MODEL)
        self.assertEqual(kompan.skills.get(GAMES).settings.limit_usd, DEFAULT_LIMIT_USD)
        self.assertEqual([e["skill"] for e in kompan.costs.log.entries()], [GAMES])
        self.assertEqual(client.calls[0]["system"][0]["text"][:60], PROMPT[:60])
        fields = set(client.calls[0]["output_config"]["format"]["schema"]["properties"])
        self.assertEqual(fields, {"wypowiedz", "opcje", "tytul_rozmowy", "gra"})
        self.assertEqual(texts(session.view()["opcje"]), QUESTION["opcje"])

    def test_the_prompt_keeps_notes_a_background_and_no_real_people(self):
        self.assertIn("tylko tłem, nie granicą", PROMPT)
        self.assertIn("nie występują prawdziwe osoby", PROMPT)


class CreatorLimitTest(unittest.TestCase):
    def test_used_up_only_says_so_without_the_ai(self):
        kompan, client, _ = with_kreator(QUESTION, kreator=FakeKreator(allowed=False, text=LIMIT_TEXT))
        session = kompan.game_skill.start()
        view = session.view()
        self.assertEqual((view["status"], view["tekst"], texts(view["opcje"])), (PRZEKAZ, LIMIT_TEXT, [NEXT]))
        self.assertFalse(view["mozna_wrocic"])
        self.assertEqual(client.calls, [])
        view = choose(session, NEXT)
        self.assertEqual((session.status, view["status"]), (END, END))

    def test_no_creator_set(self):
        kompan, client, _ = setup(QUESTION)  # Kompan without kreator_url
        view = kompan.game_skill.start().view()
        self.assertEqual(view["tekst"], NO_KREATOR)
        self.assertEqual(client.calls, [])


class IdeaTest(unittest.TestCase):
    def _to_the_idea(self, *answers, kreator=None):
        kompan, client, kreator = with_kreator(QUESTION, READY, *answers, kreator=kreator)
        session = kompan.game_skill.start()
        view = choose(session, "Kosmiczna przygoda")
        return kompan, client, kreator, session, view

    def test_the_idea_then_rozpocznij_hands_it_to_the_creator(self):
        kompan, client, kreator, session, view = self._to_the_idea()
        self.assertEqual(view["tekst"], f"{READY['wypowiedz']}\n\n{IDEA[0]}\n\n{IDEA[1]}")
        self.assertEqual((texts(view["opcje"]), view["stale"]), ([ROZPOCZNIJ, INNY_POMYSL], []))
        view = choose(session, ROZPOCZNIJ)
        self.assertEqual(kreator.orders, [(session.id, {
            "tytul": IDEA[0], "streszczenie": IDEA[1],
            "rozmowa": [{"pytanie": QUESTION["wypowiedz"], "odpowiedz": "Kosmiczna przygoda"}]})])
        self.assertEqual((view["status"], view["tekst"]), (PRZEKAZ, MAKING.format(IDEA[0])))
        self.assertEqual(len(client.calls), 2)  # ROZPOCZNIJ asks no AI
        view = choose(session, NEXT)
        self.assertEqual(view["status"], END)
        self.assertRaises(Exception, session.answer, 1)

    def test_other_idea_goes_to_the_ai(self):
        kompan, client, kreator, session, view = self._to_the_idea(OTHER)
        view = choose(session, INNY_POMYSL)
        self.assertIn("Inny pomysł", told(client))
        self.assertIn("Zamek w chmurach", view["tekst"])
        self.assertEqual(kreator.orders, [])

    def test_only_real_choices_go_to_the_creator(self):
        kompan, client, kreator = with_kreator(QUESTION, QUESTION, READY)
        session = kompan.game_skill.start()
        choose(session, INNE_PROPOZYCJE)
        choose(session, "Tajemnica w zamku")
        choose(session, ROZPOCZNIJ)
        self.assertEqual(kreator.orders[0][1]["rozmowa"],
                         [{"pytanie": QUESTION["wypowiedz"], "odpowiedz": "Tajemnica w zamku"}])

    def test_back_from_the_idea_to_the_question(self):
        kompan, client, kreator, session, view = self._to_the_idea()
        self.assertTrue(view["mozna_wrocic"])
        session.back()
        self.assertEqual(session.view()["tekst"], QUESTION["wypowiedz"])

    def test_the_creator_not_reached_try_again_or_back_to_the_idea(self):
        kompan, client, kreator, session, view = self._to_the_idea(kreator=FakeKreator(results=("blad", "blad")))
        view = choose(session, ROZPOCZNIJ)
        self.assertEqual((view["tekst"], texts(view["opcje"])), (NOT_PASSED, [RETRY, BACK_TO_IDEA]))
        view = choose(session, BACK_TO_IDEA)
        self.assertEqual(texts(view["opcje"]), [ROZPOCZNIJ, INNY_POMYSL])
        choose(session, ROZPOCZNIJ)
        view = choose(session, RETRY)
        self.assertEqual(view["tekst"], MAKING.format(IDEA[0]))
        self.assertEqual(len(kreator.orders), 3)
        self.assertEqual({o[0] for o in kreator.orders}, {session.id})  # the same game each time

    def test_the_limit_meanwhile(self):
        kompan, client, kreator, session, view = self._to_the_idea(kreator=FakeKreator(results=("limit",)))
        view = choose(session, ROZPOCZNIJ)
        self.assertEqual((view["tekst"], texts(view["opcje"])), (LIMIT_TEXT, [NEXT]))
        self.assertEqual(choose(session, NEXT)["status"], END)

    def test_an_idea_with_options_is_corrected(self):
        wrong = game("Mam pomysł.", "Tak", "Nie", idea=IDEA)
        kompan, client, _ = with_kreator(wrong, READY)
        session = kompan.game_skill.start()
        self.assertIn("przy pomyśle opcje mają być puste", told(client))
        self.assertEqual(texts(session.view()["opcje"]), [ROZPOCZNIJ, INNY_POMYSL])

    def test_an_idea_too_long_for_the_screen_is_corrected(self):
        long = game("Mam pomysł na grę.", idea=(IDEA[0], "\n".join(["Jesteś robotem."] * 12)))  # 12 lines
        kompan, client, _ = with_kreator(long, READY)
        kompan.game_skill.start()
        self.assertIn("nie mieści się na ekranie", told(client))

    def test_rozpocznij_does_not_hold_the_lock_while_the_creator_answers(self):
        kompan, client, kreator, session, view = self._to_the_idea()
        held = []
        kreator.order = lambda tid, idea: (held.append(session._lock._is_owned()), ("ok", ""))[1]
        choose(session, ROZPOCZNIJ)
        self.assertEqual(held, [False])

    def test_the_session_is_read_again_after_a_restart(self):
        kompan, client, kreator, session, view = self._to_the_idea()
        choose(session, ROZPOCZNIJ)
        again = Kompan(kompan.data, AI(client=FakeClient()), run=lambda work: work())
        restored = again.session(session.id)
        self.assertIsInstance(restored, GameSession)
        self.assertEqual(restored.view()["tekst"], MAKING.format(IDEA[0]))


class FromTheBoardTest(unittest.TestCase):
    def test_stworz_gre_goes_on_with_an_idea_left_half_way(self):
        kompan, client, kreator = with_kreator(QUESTION, QUESTION)
        first = kompan.game_skill.start()
        choose(first, "Kosmiczna przygoda")  # ZAKOŃCZ here: nothing ends
        again = kompan.game_skill.start()
        self.assertIs(again, first)
        self.assertEqual(len(client.calls), 2)  # nothing asked again
        self.assertEqual(kreator.asked, 2)  # the creator's limit: each time first

    def test_with_the_limit_used_up_only_its_text(self):
        kompan, client, kreator = with_kreator(QUESTION, QUESTION)
        first = kompan.game_skill.start()
        choose(first, "Kosmiczna przygoda")
        kreator.allowed, kreator.text = False, LIMIT_TEXT
        again = kompan.game_skill.start()
        self.assertIsNot(again, first)
        self.assertEqual(again.view()["tekst"], LIMIT_TEXT)
        self.assertEqual(len(client.calls), 2)

    def test_an_idea_waiting_for_sprobuj_is_gone_on_with(self):
        kompan, client, kreator = with_kreator(QUESTION, READY, kreator=FakeKreator(results=("blad",)))
        first = kompan.game_skill.start()
        choose(first, "Kosmiczna przygoda")
        choose(first, ROZPOCZNIJ)
        self.assertIn(RETRY, [o["tekst"] for o in first.view()["opcje"]])
        self.assertIs(kompan.game_skill.start(), first)

    def test_closed_screens_do_not_push_the_idea_out(self):
        kompan, client, kreator = with_kreator(QUESTION, QUESTION)
        first = kompan.game_skill.start()
        choose(first, "Kosmiczna przygoda")
        kreator.allowed, kreator.text = False, LIMIT_TEXT
        for _ in range(6):
            kompan.game_skill.start()
        kreator.allowed = True
        self.assertIs(kompan.game_skill.start(), first)

    def test_an_order_cut_by_a_restart_goes_on_over_the_limit(self):
        kompan, client, kreator = with_kreator(QUESTION, READY)
        session = kompan.game_skill.start()
        choose(session, "Kosmiczna przygoda")
        with session._lock:
            session._order_later()  # reached the creator, then the computer went off
        kompan.game_skill._sessions.clear()
        kreator.allowed, kreator.text = False, LIMIT_TEXT  # that order used up today's limit
        again = kompan.game_skill.start()
        self.assertEqual(again.id, session.id)
        self.assertEqual([o["tekst"] for o in again.view()["opcje"]], [RETRY, BACK_TO_IDEA])

    def test_an_idea_from_an_earlier_day_is_not_gone_on_with(self):
        kompan, client, kreator = with_kreator(QUESTION, QUESTION, QUESTION)
        first = kompan.game_skill.start()
        choose(first, "Kosmiczna przygoda")
        old = first.directory.with_name("20200101-120000-ab12")
        first.directory.rename(old)
        kompan.game_skill._sessions.clear()
        self.assertNotEqual(kompan.game_skill.start().directory, old)


class OrderingTest(unittest.TestCase):
    def test_a_second_press_while_the_creator_answers_does_nothing(self):
        kompan, client, kreator = with_kreator(QUESTION, READY, QUESTION)
        session = kompan.game_skill.start()
        choose(session, "Kosmiczna przygoda")
        calls, pressed = len(client.calls), []

        def order(tid, idea):
            session.answer(2)  # INNY POMYSŁ during the order
            pressed.append(session.view()["status"])
            return "ok", ""
        kreator.order = order
        choose(session, ROZPOCZNIJ)
        self.assertEqual(pressed, ["mysli"])
        self.assertEqual(len(client.calls), calls)  # no AI asked
        self.assertIn("Tworzę grę", session.view()["tekst"])

    def test_an_order_cut_by_a_restart_can_be_tried_again(self):
        kompan, client, kreator = with_kreator(QUESTION, READY)
        session = kompan.game_skill.start()
        choose(session, "Kosmiczna przygoda")
        with session._lock:
            session._order_later()  # the computer goes off before the creator answers
        kompan.game_skill._sessions.clear()
        again = kompan.game_skill.get(session.id)
        self.assertEqual([o["tekst"] for o in again.view()["opcje"]], [RETRY, BACK_TO_IDEA])
        choose(again, RETRY)
        self.assertEqual(kreator.orders[-1][0], session.id)  # the same id: the creator makes it once

    def test_a_finished_idea_is_not_gone_on_with(self):
        kompan, client, kreator = with_kreator(QUESTION, READY, QUESTION)
        first = kompan.game_skill.start()
        choose(first, "Kosmiczna przygoda")
        choose(first, ROZPOCZNIJ)
        choose(first, NEXT)
        self.assertIsNot(kompan.game_skill.start(), first)


class OwnOfferTest(unittest.TestCase):
    def test_only_a_proposal_to_make_a_game(self):
        for text in ("Zróbmy z tego grę", "Wymyślmy nową grę", "Stwórzmy grę o tym", "zrób grę"):
            self.assertTrue(games.OWN_OFFER.search(text), text)
        for text in ("Zróbmy quiz o tej grze", "Zrób przerwę, gdy Kuba gra na gitarze", "Lubię tę grę"):
            self.assertFalse(games.OWN_OFFER.search(text), text)


class FromConversationTest(unittest.TestCase):
    def test_offered_and_back_to_the_conversation(self):
        kompan, client, kreator = with_kreator(CHAT, QUESTION, READY, AFTER)
        conversation = kompan.new()
        self.assertEqual(texts(conversation.view()["opcje"]), ["Tak", "Nie", OFFER])
        choose(conversation, OFFER)
        session = conversation.active()
        self.assertIsInstance(session, GameSession)
        self.assertIn(f"«{SENTENCES}»", told(client))
        choose(session, "Kosmiczna przygoda")
        choose(session, ROZPOCZNIJ)
        view = choose(session, NEXT)
        self.assertIn(f"Wybór: {OFFER} (Gra „{IDEA[0]}” się tworzy, będzie na planszy gier.)", told(client))
        self.assertEqual((view["id"], view["tekst"]), (conversation.id, AFTER["wypowiedz"]))
        self.assertEqual([e["skill"] for e in kompan.costs.log.entries()],
                         [CONVERSATION, GAMES, GAMES, CONVERSATION])

    def test_wroc_on_the_first_question_goes_back(self):
        kompan, client, kreator = with_kreator(CHAT, QUESTION)
        conversation = kompan.new()
        choose(conversation, OFFER)
        session = conversation.active()
        self.assertTrue(session.view()["mozna_wrocic"])
        session.back()
        self.assertEqual(session.status, END)
        self.assertIs(conversation.active(), conversation)
        self.assertEqual(conversation.view()["tekst"], CHAT["wypowiedz"])

    def test_not_offered_when_no_game_can_be_made(self):
        kompan, client, kreator = with_kreator(CHAT, PLAIN, kreator=FakeKreator(allowed=False, text=LIMIT_TEXT))
        conversation = kompan.new()
        self.assertEqual(texts(conversation.view()["opcje"]), ["Tak", "Nie"])
        self.assertIn("pole skill", told(client))  # sent back: Gry is not among the skills now

    def test_not_offered_over_its_own_cost_limit(self):
        from test_listy import ONE_USD
        kompan, client, kreator = with_kreator(CHAT, PLAIN, gry=1.0)
        kompan.costs.add(DEFAULT_MODEL, ONE_USD, GAMES)
        conversation = kompan.new()
        self.assertEqual(texts(conversation.view()["opcje"]), ["Tak", "Nie"])
        self.assertIn("pole skill", told(client))  # sent back: Gry is not among the skills now

    def test_the_creators_limit_is_asked_at_most_every_few_minutes(self):
        kompan, client, kreator = with_kreator()
        now = [1000.0]
        kompan.game_skill.clock = lambda: now[0]
        skill = kompan.game_skill
        self.assertTrue(skill.available())
        self.assertTrue(skill.available())
        self.assertEqual(kreator.asked, 1)
        now[0] += games.LIMIT_CHECK_S
        kreator.allowed = False
        self.assertFalse(skill.available())
        self.assertEqual(kreator.asked, 2)


class KreatorClientTest(unittest.TestCase):
    def test_no_address_no_games(self):
        self.assertEqual(Kreator("").limit(), (False, NO_KREATOR))
        self.assertEqual(Kreator("").order("x", {}), ("limit", NO_KREATOR))

    def test_not_reached(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            self.assertEqual(Kreator("http://kreator").limit(), (False, NO_KREATOR))
            self.assertEqual(Kreator("http://kreator").order("x", {"tytul": "a"}), ("blad", ""))


@unittest.skipIf(TestClient is None, "brak fastapi / httpx (requirements-dev.txt)")
class ApiTest(unittest.TestCase):
    def test_the_games_board_starts_the_skill(self):
        kompan = Kompan(Path(tempfile.mkdtemp()), AI(client=FakeClient(QUESTION)), run=lambda work: work())
        kompan.game_skill.kreator = FakeKreator()
        old = app.state.kompan
        app.state.kompan = kompan
        try:
            api = TestClient(app)
            new = api.post("/v1/kompan/rozmowy", json={"umiejetnosc": "gry"}).json()
            self.assertIsInstance(kompan.session(new["id"]), GameSession)
            self.assertEqual(new["tekst"], QUESTION["wypowiedz"])
            self.assertIn("gry_rozpocznij", api.get("/v1/kompan/health").json()["interface"])
        finally:
            app.state.kompan = old


if __name__ == "__main__":
    unittest.main()
