"""Biograf, Nauczyciel and reading the earlier poems (docs/kompan.md), with a
fake AI: no internet, no key, no cost. All the data are made up."""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_kompan import SAVED_POEM, said, texts  # noqa: E402  (sets the environment of the tests)
from test_kreator import FakeClient  # noqa: E402
from test_listy import choose, told  # noqa: E402

from kompan.nauka import Progress  # noqa: E402
from kompan.rozmowa import BLISKO, DONT_SAVE, FIX, FIXED, NEXT, PYTANIE, SAVE, Kompan  # noqa: E402
from kompan.skills import SkillSettings  # noqa: E402
from kompan.skills import biographer, poems, teacher  # noqa: E402
from kompan.skills.session import END  # noqa: E402
from kreator.ai import AI  # noqa: E402

try:
    from fastapi.testclient import TestClient

    from kompan.app import app
except ImportError:
    TestClient = None

SETTINGS = SkillSettings("claude-sonnet-5-5", "medium", 1.0)
SENTENCES = "Opowiadał o jeziorze i łódce."


def setup(*answers, on=True, data=None):
    client = FakeClient(*answers)
    kompan = Kompan(data or Path(tempfile.mkdtemp()), AI(client=client), run=lambda work: work(),
                    read_earlier_poems=on, biographer_settings=SETTINGS if on else None,
                    teacher_settings=SETTINGS if on else None)
    if on:
        kompan.teacher.shuffle = lambda options: options.reverse()
    return kompan, client


def asked(text, *options, fragment=None):
    chapter, title, sentences = fragment or ("", "", [])
    return {"wypowiedz": text, "opcje": list(options), "tytul_rozmowy": "Jezioro",
            "fragment": {"rozdzial": chapter, "tytul": title,
                         "zdania": [{"tekst": t, "wybor": w} for t, w in sentences]}}


def lesson(text, *options, topic="Astronomia", check=("", 0), summary=""):
    return {"wypowiedz": text, "opcje": list(options), "tytul_rozmowy": "Księżyc", "temat": topic,
            "sprawdzenie": {"pojecie": check[0], "poprawna": check[1]}, "podsumowanie_lekcji": summary}


WHERE = asked("Gdzie to było?", "Nad jeziorem", "W mieście")
HOW = asked("Jak tam było?", "Bałem się wody", "Było spokojnie")
GOOD = asked("", fragment=("Dzieciństwo", "Łódka", [("To było nad jeziorem.", "Nad jeziorem"),
                                                    ("Bałem się wody.", "Bałem się wody")]))
INVENTED = asked("", fragment=("Dzieciństwo", "Łódka", [("To było nad jeziorem.", "Nad jeziorem"),
                                                        ("Tata mnie uspokoił.", "Tata mnie uspokoił")]))
MOON = lesson("Księżyc świeci odbitym światłem Słońca.", "Dalej", "Wyjaśnij inaczej")
CHECK = lesson("Skąd Księżyc ma światło?", "Od Słońca", "Z wulkanów", check=("światło Księżyca", 1))
SUMMARY = lesson("", summary="Księżyc odbija światło Słońca.")


class OffByDefaultTest(unittest.TestCase):
    def test_nothing_changes(self):
        kompan, client = setup(said("O czym?", "A", "B"), on=False)
        self.assertEqual([s.name for s in kompan.skills.all()], ["rozmowa", "listy", "wiersze", "gry"])
        kompan.poems.save(*SAVED_POEM, "inna")
        self.assertEqual(kompan.new_poem().status, PYTANIE)  # the AI at once, no question of the program
        self.assertNotIn("Wcześniejsze wiersze tej osoby", client.calls[0]["system"][0]["text"])


class BiographerTest(unittest.TestCase):
    def test_a_fragment_from_the_chosen_answers(self):
        kompan, client = setup(WHERE, HOW, GOOD)
        session = kompan.biographer.start()
        self.assertIn(biographer.KEPT_NONE.strip(), told(client))
        choose(session, "Nad jeziorem")
        view = choose(session, "Bałem się wody")
        self.assertEqual((texts(view["opcje"]), view["stale"]), ([SAVE, FIX, DONT_SAVE], []))
        self.assertIn("To było nad jeziorem. Bałem się wody.", view["tekst"])
        self.assertIn("Zapisać to w rozdziale „Dzieciństwo”?", view["tekst"])
        self.assertEqual(kompan.biographer.biography.all(), [])  # only after Zapisz
        self.assertEqual(texts(choose(session, SAVE)["opcje"]), [NEXT])
        choose(session, NEXT)
        self.assertEqual(session.status, END)
        [fragment] = kompan.biographer.biography.all()
        self.assertEqual(fragment["zdania"][1], {"tekst": "Bałem się wody.", "pytanie": "Jak tam było?",
                                                 "odpowiedz": "Bałem się wody"})
        self.assertEqual({e["skill"] for e in kompan.costs.log.entries()}, {"biograf"})

    def test_a_sentence_nobody_chose_is_sent_back(self):
        kompan, client = setup(WHERE, HOW, INVENTED, GOOD)
        session = kompan.biographer.start()
        choose(session, "Nad jeziorem")
        view = choose(session, "Bałem się wody")
        self.assertIn("zdanie „Tata mnie uspokoił.”", told(client))
        self.assertNotIn("Tata", view["tekst"])

    def test_an_answer_taken_back_or_a_fixed_button_is_not_a_source(self):
        kompan, client = setup(WHERE, HOW, HOW, HOW, GOOD, HOW)
        session = kompan.biographer.start()
        choose(session, "Nad jeziorem")
        session.back()
        choose(session, "W mieście")
        choose(session, BLISKO)
        choose(session, "Bałem się wody")
        self.assertIn("zdanie „To było nad jeziorem.”", told(client))
        self.assertNotIn("zdanie „Bałem się wody.”", told(client))

    def test_popraw_and_not_saved(self):
        kompan, client = setup(WHERE, HOW, GOOD, HOW, GOOD)
        session = kompan.biographer.start()
        choose(session, "Nad jeziorem")
        choose(session, "Bałem się wody")
        choose(session, FIX)
        self.assertIn("Popraw fragment.", told(client))
        choose(session, "Bałem się wody")
        choose(session, DONT_SAVE)
        self.assertEqual((session.status, kompan.biographer.biography.all()), (END, []))

    def test_a_saved_fragment_changed(self):
        kompan, client = setup(HOW, GOOD)
        biography = kompan.biographer.biography
        old = biography.save("Dzieciństwo", "Łódka", [{"tekst": "To było nad jeziorem.", "pytanie": "Gdzie to było?",
                                                       "odpowiedz": "Nad jeziorem"}], "s1")
        session = kompan.biographer.fix(old["id"])
        self.assertIn("«To było nad jeziorem.» z wyboru «Nad jeziorem»", told(client))
        choose(session, "Bałem się wody")
        choose(session, SAVE)
        [fragment] = biography.all()
        self.assertEqual((fragment["id"], len(fragment["zdania"]), len(fragment["wersje"])), (old["id"], 2, 1))
        self.assertTrue(biography.remove(old["id"]))
        self.assertEqual(biography.all(), [])
        self.assertTrue((biography.directory / "usuniete" / f"{old['id']}.json").is_file())

    def test_a_long_fragment_in_parts_and_wroc_between_them(self):
        long = asked("", fragment=("Dzieciństwo", "Łódka", [("Woda była ciemna i zimna. " * 7, "Nad jeziorem")] * 12))
        kompan, _ = setup(WHERE, long)
        session = kompan.biographer.start()
        first = choose(session, "Nad jeziorem")
        self.assertEqual(texts(first["opcje"]), [NEXT])
        self.assertNotEqual(choose(session, NEXT)["tekst"], first["tekst"])
        session.back()
        self.assertEqual(session.view()["tekst"], first["tekst"])

    def test_from_the_conversation_and_back(self):
        chat = said("Opowiesz?", "Tak", "Nie", skill=("biograf", [], "", SENTENCES))
        kompan, client = setup(chat, WHERE, HOW, GOOD, said("Co teraz?", "A", "B"))
        conversation = kompan.new()
        choose(conversation, biographer.OFFER)
        session = conversation.active()
        self.assertIn(f"«{SENTENCES}»", told(client))
        choose(session, "Nad jeziorem")
        choose(session, "Bałem się wody")
        choose(session, SAVE)
        choose(session, NEXT)
        self.assertIs(conversation.active(), conversation)
        self.assertIn("(Fragment historii „Łódka” zapisany.)", told(client))

    def test_after_a_restart_the_choices_are_still_there(self):
        kompan, _ = setup(WHERE, HOW)
        session = kompan.biographer.start()
        choose(session, "Nad jeziorem")
        again, _ = setup(GOOD, data=kompan.data)
        resumed = again.biographer.start()
        self.assertEqual(resumed.id, session.id)
        self.assertIn("To było nad jeziorem.", choose(resumed, "Bałem się wody")["tekst"])


class TeacherTest(unittest.TestCase):
    def concepts(self, kompan):
        return kompan.teacher.progress.load()["pojecia"]

    def test_a_checking_question_mixed_with_nie_wiem(self):
        kompan, client = setup(MOON, CHECK, MOON)
        session = kompan.teacher.start()
        self.assertEqual(texts(session.view()["stale"]), FIXED)
        view = choose(session, "Dalej")
        self.assertEqual(texts(view["opcje"]), ["Z wulkanów", "Od Słońca", teacher.DONT_KNOW])  # reversed
        self.assertEqual(view["stale"], [])
        choose(session, "Od Słońca")
        self.assertIn("Wybór: Od Słońca (Dobra odpowiedź.)", told(client))
        [concept] = self.concepts(kompan)
        self.assertEqual((concept["pojecie"], concept["dobrze"], concept["zle"]), ("światło Księżyca", 1, 0))

    def test_wrong_and_not_known(self):
        for chosen, info in (("Z wulkanów", "(Zła odpowiedź. Poprawna: „Od Słońca”.)"),
                             (teacher.DONT_KNOW, "(Ta osoba nie wie. Poprawna: „Od Słońca”.)")):
            kompan, client = setup(CHECK, MOON)
            choose(kompan.teacher.start(), chosen)
            self.assertIn(info, told(client))
            self.assertEqual(self.concepts(kompan)[0]["zle"], 1)

    def test_wroc_takes_the_result_back(self):
        kompan, client = setup(CHECK, MOON, MOON)
        session = kompan.teacher.start()
        choose(session, "Z wulkanów")
        session.back()
        self.assertEqual(self.concepts(kompan), [])
        choose(session, "Od Słońca")
        self.assertEqual((self.concepts(kompan)[0]["dobrze"], self.concepts(kompan)[0]["zle"]), (1, 0))
        self.assertNotIn("Zła odpowiedź", told(client))

    def test_nie_wiem_from_the_ai_is_not_doubled(self):
        own = lesson("Skąd?", "Nie wiem", "Od Słońca", "Z wulkanów", check=("światło", 2))
        kompan, client = setup(own, MOON)
        session = kompan.teacher.start()
        self.assertEqual(texts(session.view()["opcje"]), ["Z wulkanów", "Od Słońca", "Nie wiem"])
        choose(session, "Od Słońca")
        self.assertIn("(Dobra odpowiedź.)", told(client))

    def test_a_bad_checking_question_is_sent_back(self):
        kompan, client = setup(lesson("Skąd?", "A", "B", topic="", check=("światło", 3)), CHECK)
        kompan.teacher.start()
        self.assertIn("numer poprawnej odpowiedzi", told(client))
        self.assertIn("podaj temat", told(client))

    def test_the_end_of_the_lesson_and_the_next_one(self):
        kompan, client = setup(CHECK, SUMMARY, MOON, SUMMARY, MOON)
        session = kompan.teacher.start()
        self.assertIn("To pierwsza lekcja", told(client))
        view = choose(session, "Z wulkanów")
        self.assertEqual(texts(view["opcje"]), [teacher.FINISH, teacher.GO_ON])
        choose(session, teacher.GO_ON)
        choose(session, "Dalej")
        choose(session, teacher.FINISH)
        self.assertEqual(session.status, END)
        tomorrow = date.fromordinal(kompan.teacher.progress.today().toordinal() + 1)
        kompan.teacher.progress.today = lambda: tomorrow
        kompan.teacher.start()
        self.assertIn("Astronomia: Księżyc odbija światło Słońca.", told(client))
        self.assertIn("Do powtórki dziś:\n- Astronomia: światło Księżyca", told(client))

    def test_the_reviews_come_later_and_later(self):
        now = [date(2027, 1, 1)]
        progress = Progress(Path(tempfile.mkdtemp()), today=lambda: now[0])
        days = []
        for _ in range(3):
            progress.answered("T", "p", True)
            progress.answered("T", "P", True)  # the same day again: no further
            following = date.fromisoformat(progress.load()["pojecia"][0]["nastepna"])
            days.append((following - now[0]).days)
            self.assertEqual(progress.due(), [])
            now[0] = following
            self.assertEqual(len(progress.due()), 1)
        self.assertEqual(days, [1, 3, 7])
        progress.answered("T", "p", False)
        self.assertEqual(progress.load()["pojecia"][0]["pudelko"], 0)


class EarlierPoemsTest(unittest.TestCase):
    ASK = said("O czym?", "O burzy", "O kocie")

    def with_poems(self, *answers):
        kompan, client = setup(*answers)
        kompan.poems.save("Kot", "Kot śpi\nna oknie", "inna")
        (kompan.data / poems.OWN_POEMS).mkdir()
        (kompan.data / poems.OWN_POEMS / "a.txt").write_text("Radio\nCudzy głos\nw skrzynce", encoding="utf-8")
        return kompan, client

    def test_read_only_after_tak(self):
        kompan, client = self.with_poems(self.ASK)
        session = kompan.new_poem()
        view = session.view()
        self.assertEqual((view["status"], view["tekst"], client.calls), ("przekaz", poems.READ_ASK, []))
        self.assertEqual(choose(session, poems.READ)["tekst"], "O czym?")
        self.assertIn("jej własnymi słowami: „Radio”\n«Cudzy głos\nw skrzynce»", told(client))
        self.assertIn("razem z Tobą: „Kot”", told(client))
        self.assertIn("## Wcześniejsze wiersze tej osoby", client.calls[0]["system"][0]["text"])

    def test_without_them(self):
        kompan, client = self.with_poems(self.ASK)
        choose(kompan.new_poem(), poems.DONT_READ)
        self.assertNotIn("Cudzy głos", told(client))
        self.assertEqual(client.calls[0]["system"][0]["text"], poems.PROMPT)

    def test_wroc_one_screen_at_a_time(self):
        chat = said("Leje.", "Tak", "Nie", skill=("wiersze", [], "", "O deszczu."))
        kompan, client = self.with_poems(chat, self.ASK, self.ASK)
        conversation = kompan.new()
        choose(conversation, poems.OFFER)
        session = conversation.active()
        choose(session, poems.READ)
        session.back()  # the AI's first question -> the program's question
        self.assertEqual(session.view()["tekst"], poems.READ_ASK)
        choose(session, poems.DONT_READ)
        self.assertNotIn("Cudzy głos", told(client))
        session.back()
        session.back()  # -> the conversation
        self.assertIs(conversation.active(), conversation)

    def test_no_question_without_poems_or_when_fixing_one(self):
        kompan, _ = setup(self.ASK)
        self.assertEqual(kompan.new_poem().status, PYTANIE)
        kompan, client = self.with_poems(self.ASK)
        self.assertEqual(kompan.fix_poem(kompan.poems.all()[0]["id"]).status, PYTANIE)
        self.assertNotIn("Cudzy głos", told(client))

    def test_whole_poems_up_to_the_limit(self):
        kompan, _ = self.with_poems()
        for i in range(12):
            kompan.poems.save(f"W{i}", f"wers {i}\n" * 150, "inna")
        text = kompan.poem_skill.earlier_poems()
        self.assertLessEqual(len(text), poems.EARLIER_CHARS + 100)
        self.assertIn("„Radio”", text)
        self.assertEqual(text.count("«"), text.count("»"))


class WordsTest(unittest.TestCase):
    def test_no_forbidden_words_in_the_prompts(self):
        for prompt in (biographer.PROMPT, teacher.PROMPT, poems.EARLIER_PROMPT):
            for word in ("opiekun", "niepełnospraw"):
                self.assertNotIn(word, prompt.lower())


class TrialTest(unittest.TestCase):
    def test_the_console(self):
        from tools.kompan_proba import build, play

        client = FakeClient(MOON, CHECK, SUMMARY)
        kompan = build(Path(tempfile.mkdtemp()), AI(client=client), 1.0)
        keys, shown = iter(["1", "x", "3", "1"]), []
        play(kompan, "nauczyciel", read=lambda prompt: next(keys), write=shown.append)
        self.assertIn("\n[Koniec sesji]", shown)
        self.assertIn("Tymon", client.calls[0]["system"][1]["text"])


@unittest.skipIf(TestClient is None, "fastapi not installed")
class ApiTest(unittest.TestCase):
    def api(self, kompan):
        old = app.state.kompan
        app.state.kompan = kompan
        self.addCleanup(setattr, app.state, "kompan", old)
        return TestClient(app)

    def test_on(self):
        kompan, _ = setup(WHERE, HOW, GOOD, MOON)
        api = self.api(kompan)
        view = api.post("/v1/kompan/rozmowy", json={"umiejetnosc": "biograf"}).json()
        for _ in range(3):
            view = api.post(f"/v1/kompan/rozmowy/{view['id']}/odpowiedz", json={"opcja": 1}).json()
        [chapter] = api.get("/v1/kompan/biografia").json()["rozdzialy"]
        [fragment] = chapter["fragmenty"]
        self.assertEqual(fragment["tekst"], "To było nad jeziorem. Bałem się wody.")
        self.assertEqual(api.post(f"/v1/kompan/biografia/{fragment['id']}/usun").json(), {"rozdzialy": []})
        self.assertEqual(api.post("/v1/kompan/biografia/nie-ma/usun").status_code, 404)
        self.assertEqual(api.post("/v1/kompan/rozmowy", json={"umiejetnosc": "biograf", "fragment": "x"}).status_code,
                         404)
        lesson_view = api.post("/v1/kompan/rozmowy", json={"umiejetnosc": "nauczyciel"}).json()
        self.assertEqual(lesson_view["tekst"], MOON["wypowiedz"])
        self.assertEqual(api.get("/v1/kompan/nauka").json(), {"pojecia": [], "lekcje": [], "do_powtorki": []})
        self.assertIn("biograf", api.get("/v1/kompan/health").json()["umiejetnosci"])

    def test_off(self):
        api = self.api(setup(on=False)[0])
        for name in ("biograf", "nauczyciel"):
            self.assertEqual(api.post("/v1/kompan/rozmowy", json={"umiejetnosc": name}).status_code, 404)
        self.assertEqual(api.get("/v1/kompan/biografia").status_code, 404)
        self.assertEqual(api.get("/v1/kompan/nauka").status_code, 404)


if __name__ == "__main__":
    unittest.main()
