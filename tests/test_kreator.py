"""The game creator's API and AI (kreator/) with a fake AI - no internet,
no key, no cost. FakeClient is used by the tests of Kompan too. The
conversation about a game is Kompan's skill Gry (tests/test_gry.py)."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

DATA = Path(tempfile.mkdtemp())
os.environ["AP_GRA_DATA"] = str(DATA)
# The tests make many games - no limit here (test_limity.py and test_the_limit below)
os.environ["AP_GRA_LIMIT_DZIEN"] = os.environ["AP_GRA_LIMIT_TYDZIEN"] = "0"

from kreator.ai import AI, AIError  # noqa: E402
from engine.log import Log  # noqa: E402

try:
    from fastapi.testclient import TestClient

    from kreator.app import app
except ImportError:
    TestClient = None


def question(text, *options):
    return {"pytanie": text, "opcje": list(options), "koniec": False, "tytul": "", "streszczenie": ""}


def summary(title, text):
    return {"pytanie": "", "opcje": [], "koniec": True, "tytul": title, "streszczenie": text}


def response(answer, stop_reason="end_turn"):
    text = answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=120, output_tokens=40, cache_read_input_tokens=0),
        stop_reason=stop_reason, model="claude-opus-5-5", _request_id="req_test")


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(())  # the events are not needed: get_final_message() has it all

    def get_final_message(self):
        return self.message


class FakeClient:
    """Gives the prepared answers in order; remembers what was sent. Like
    the SDK: client.beta.messages.stream(...) -> with ... as s: s.get_final_message()."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self.stream))

    def stream(self, **request):
        self.calls.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if hasattr(answer, "get_final_message"):  # a stream prepared by the test
            return answer
        if isinstance(answer, SimpleNamespace):
            return FakeStream(answer)
        return FakeStream(response(answer))


Q1 = question("Jaką historię chcesz przeżyć?", "Kryminał", "Romans", "Przygoda")


class LogTest(unittest.TestCase):
    def test_lines_appended(self):
        log = Log(Path(tempfile.mkdtemp()) / "a" / "log.jsonl")
        log.write("jeden", x=1)
        log.write("dwa", tekst="zażółć")
        self.assertEqual([e["rodzaj"] for e in log.entries()], ["jeden", "dwa"])
        self.assertIn("zażółć", log.path.read_text(encoding="utf-8"))


@unittest.skipIf(TestClient is None, "brak fastapi / httpx (requirements-dev.txt)")
class KreatorApiTest(unittest.TestCase):
    def setUp(self):
        self.client_ai = FakeClient()
        app.state.ai = AI(client=self.client_ai)
        app.state.narrator = None
        self.client = TestClient(app)

    def test_the_limit(self):
        from unittest import mock
        made = [{"status": "gotowa", "utworzona": "2026-11-23T08:00:00+00:00"}]
        with mock.patch.dict(os.environ, {"AP_GRA_LIMIT_DZIEN": "1"}),                 mock.patch.object(app.state.workshop, "views", return_value=made),                 mock.patch("kreator.limity.datetime") as clock:
            from datetime import datetime, timezone
            clock.now.return_value = datetime(2026, 11, 23, 20, 0, tzinfo=timezone.utc)
            clock.fromisoformat = datetime.fromisoformat
            view = self.client.get("/v1/kreator/limit").json()
        self.assertEqual(view, {"wolno": False, "tekst": "Dzisiejsza gra już powstała. Następną stworzymy jutro."})
        self.assertEqual(self.client_ai.calls, [])  # nothing asked - the limit costs nothing

    def test_idea_from_kompan(self):
        from unittest import mock
        idea = {"id": "20261227-150000-ab12", "tytul": "Robot w kosmosie",
                "streszczenie": "Mały robot szuka drogi do domu.",
                "rozmowa": [{"pytanie": "Gdzie?", "odpowiedz": "W kosmosie"}]}
        added = []
        task = mock.Mock(view=lambda: {"id": idea["id"], "status": "w_toku"})
        with mock.patch.object(app.state.workshop, "views", return_value=[]), \
                mock.patch.object(app.state.workshop, "get", side_effect=[None, task]), \
                mock.patch.object(app.state.workshop, "add",
                                  side_effect=lambda tid, i: added.append((tid, i)) or task):
            self.assertEqual(self.client.get("/v1/kreator/limit").json(), {"wolno": True, "tekst": ""})
            response = self.client.post("/v1/kreator/zadania", json=idea)
            self.assertEqual((response.status_code, response.json()["status"]), (200, "w_toku"))
            # Again (Kompan repeats after an error): the same game, nothing new
            self.assertEqual(self.client.post("/v1/kreator/zadania", json=idea).status_code, 200)
        self.assertEqual(added, [(idea["id"], {k: idea[k] for k in ("tytul", "streszczenie", "rozmowa")})])
        self.assertEqual(self.client_ai.calls, [])

    def test_idea_from_kompan_over_the_limit_and_wrong(self):
        from unittest import mock
        idea = {"id": "20261227-150000-ab12", "tytul": "Robot", "streszczenie": "Robot."}
        with mock.patch.object(app.state.workshop, "get", return_value=None), \
                mock.patch.object(app.state.workshop, "add") as add, \
                mock.patch("kreator.app.blocked", return_value="Dzisiejsza gra już powstała."):
            self.assertEqual(self.client.get("/v1/kreator/limit").json(),
                             {"wolno": False, "tekst": "Dzisiejsza gra już powstała."})
            response = self.client.post("/v1/kreator/zadania", json=idea)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json(), {"error": "Dzisiejsza gra już powstała.", "limit": True})
            for wrong in ({**idea, "id": "../x"}, {**idea, "tytul": ""}, {**idea, "tytul": "x" * 41}):
                self.assertEqual(self.client.post("/v1/kreator/zadania", json=wrong).status_code, 422)
        add.assert_not_called()

    def test_errors_and_health(self):
        self.assertEqual(self.client.post("/v1/kreator/rozmowy").status_code, 404)  # gone (#170)
        self.assertEqual(self.client.get("/v1/kreator/audio/abc.wav").status_code, 404)
        health = self.client.get("/v1/kreator/health").json()
        self.assertTrue(health["ok"])
        self.assertEqual(health["interface"]["stworz_gre"], {"text": "Stwórz grę", "audio": None})


class AiTest(unittest.TestCase):
    def test_request_shape(self):
        client = FakeClient(Q1)
        log = Log(Path(tempfile.mkdtemp()) / "log.jsonl")
        AI(client=client).ask(log, "test", "system", [{"role": "user", "content": "x"}], {"type": "object"})
        request = client.calls[0]
        self.assertEqual(request["fallbacks"], "default")
        self.assertEqual(request["betas"], ["server-side-fallback-2026-07-01"])
        self.assertEqual(request["output_config"]["effort"], "medium")
        self.assertNotIn("temperature", request)

    def test_text_after_a_fallback(self):
        # The first model stopped mid-answer, the fallback model answered again
        message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text='{"pytanie": "Jaka'),
                     SimpleNamespace(type="fallback"),
                     SimpleNamespace(type="text", text=json.dumps(Q1, ensure_ascii=False))],
            usage=SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0),
            stop_reason="end_turn", model="claude-opus-4-8", _request_id="r")
        answer = AI(client=FakeClient(message)).ask(Log(Path(tempfile.mkdtemp()) / "l.jsonl"), "t", "s", [], {})
        self.assertEqual(answer, Q1)

    def test_game_settings(self):
        client = FakeClient(Q1)
        AI(client=client).ask(Log(Path(tempfile.mkdtemp()) / "l.jsonl"), "t", "s", [], {},
                              effort="high", max_tokens=64000)
        self.assertEqual(client.calls[0]["output_config"]["effort"], "high")
        self.assertEqual(client.calls[0]["max_tokens"], 64000)

    def test_cut_off_answer(self):
        client = FakeClient(response(Q1, stop_reason="max_tokens"))
        with self.assertRaises(AIError):
            AI(client=client).ask(Log(Path(tempfile.mkdtemp()) / "l.jsonl"), "t", "s", [], {})

    def test_last_answer_and_error(self):
        """For the health of the service (ablelab-plany #105): times and the kind, no text."""
        class BadRequestError(Exception):
            pass

        log = Log(Path(tempfile.mkdtemp()) / "l.jsonl")
        ai = AI(client=FakeClient(BadRequestError("Your credit balance is too low to access the API"),
                                  response(Q1, stop_reason="refusal"), Q1, ConnectionError("x")))
        self.assertEqual((ai.last_ok, ai.last_error), (None, None))
        for kind in ("no_credit", "AIError"):
            with self.assertRaises(AIError):
                ai.ask(log, "t", "s", [], {})
            self.assertEqual(ai.last_error["kind"], kind)
        self.assertIsNone(ai.last_ok)
        ai.ask(log, "t", "s", [], {})
        self.assertTrue(ai.last_ok >= ai.last_error["at"])
        with self.assertRaises(AIError):
            ai.search(log, "t", "s", [], [])
        self.assertEqual(ai.last_error["kind"], "offline")
        self.assertEqual(set(ai.last_error), {"at", "kind"})


if __name__ == "__main__":
    unittest.main()
