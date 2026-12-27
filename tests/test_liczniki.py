"""tools/liczniki.py: daily counters of the AI agents from made-up logs."""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.liczniki import FILE, record  # noqa: E402


def entry(kind, time, **data):
    return json.dumps({"czas": time, "rodzaj": kind, **data})


TOKENS = {"wejscie": 100, "wyjscie": 1000, "z_pamieci": 20000, "do_pamieci": 500}


class RecordTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        self.log = self.data / "rozmowy" / "r1" / "log.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.write_text("\n".join([
            entry("odpowiedz_uzytkownika", "2026-12-01T19:58:00+00:00", numer=1, tekst="tekst"),
            entry("ai_zapytanie", "2026-12-01T19:59:00+00:00", cel="rozmowa", zapytanie={"messages": []}),
            entry("ai_odpowiedz", "2026-12-01T20:00:00+00:00", cel="rozmowa", model="claude-opus-5-5",
                  odpowiedz="tekst", tokeny=TOKENS),
            entry("odpowiedz_ai_odrzucona", "2026-12-01T20:00:01+00:00", proba=1, problemy=["tekst"]),
            entry("ai_odpowiedz", "2026-12-01T20:10:00+00:00", cel="szukanie", model="claude-sonnet-5-5",
                  tokeny=TOKENS, wyszukiwania=2),
            entry("odpowiedz_ai_pominieta", "2026-12-01T20:10:30+00:00", powod="użytkownik wrócił"),
            entry("ai_przerwane", "2026-12-01T20:11:00+00:00", cel="rozmowa", tokeny=None),
            entry("odpowiedz_ai_pominieta", "2026-12-01T20:11:01+00:00", powod="użytkownik wrócił", przerwana=True),
            entry("wiadomosc_do_wysylki", "2026-12-01T20:12:00+00:00", do=["Mama"], tresc="tekst"),
            entry("limit_dzienny", "2026-12-01T20:13:00+00:00", usd=5.0),
            entry("ai_odpowiedz", "2026-12-01T23:30:00+00:00", cel="streszczenie", model="claude-opus-5-5",
                  tokeny=TOKENS),  # 00:30 in Poland - the next day
            entry("ai_odpowiedz", "2026-12-03T10:00:00+00:00", cel="rozmowa", model="claude-opus-5-5",
                  tokeny=TOKENS),  # today: not finished yet
        ]) + "\n", encoding="utf-8")
        other = self.data / "rozmowy" / "r2" / "log.jsonl"  # only the user's choices
        other.parent.mkdir(parents=True)
        other.write_text("\n".join(entry("odpowiedz_uzytkownika", f"2026-12-01T21:0{i}:00+00:00", numer=1)
                                   for i in range(3)) + "\n", encoding="utf-8")

    def written(self):
        return [json.loads(x) for x in (self.data / FILE).read_text(encoding="utf-8").splitlines()]

    def test_finished_days_in_the_loop_format(self):
        lines = record(self.data, "user.kompan", today=date(2026, 12, 3))
        self.assertEqual([x["day"] for x in lines], ["2026-12-01", "2026-12-02"])
        first = lines[0]
        self.assertEqual(set(first), {"agent", "time", "model", "tokens", "usd", "runs", "done", "session", "day",
                                      "quality"})
        self.assertEqual((first["agent"], first["time"], first["runs"], first["session"]),
                         ("user.kompan", "2026-12-01T20:10:00Z", 2, None))
        self.assertEqual(first["tokens"], {"input": 200, "output": 2000, "cache_read": 40000, "cache_write": 1000})
        self.assertEqual(first["model"], "claude-opus-5-5, claude-sonnet-5-5")
        opus = (100 * 4 + 1000 * 20 + 20000 * 0.2 + 500 * 5) / 1_000_000
        sonnet = (100 * 2 + 1000 * 10 + 20000 * 0.1 + 500 * 2.5) / 1_000_000
        self.assertAlmostEqual(first["usd"], round(opus + sonnet + 2 * 0.01, 4))
        quality = dict(first["quality"])
        self.assertAlmostEqual(quality.pop("usd_per_answer"), round(first["usd"] / 2, 4))
        self.assertAlmostEqual(quality.pop("wasted_usd"), round(opus + sonnet + 2 * 0.01, 4))  # rejected + dropped
        self.assertEqual(quality, {"wasted": {"rejected": 1, "dropped": 2, "stopped": 1}, "conversations": 2,
                                   "steps_per_conversation": 2.0, "stopped_by_limit": 1, "messages_sent": 1})
        self.assertEqual(lines[1]["quality"]["wasted"], {"rejected": 0, "dropped": 0, "stopped": 0})
        self.assertEqual(lines[1]["quality"]["conversations"], 0)
        self.assertEqual(self.written(), lines)
        self.assertNotIn("tekst", (self.data / FILE).read_text(encoding="utf-8"))

    def test_each_day_once(self):
        record(self.data, "user.kompan", today=date(2026, 12, 2))
        self.assertEqual(record(self.data, "user.kompan", today=date(2026, 12, 2)), [])
        self.assertEqual([x["day"] for x in record(self.data, "user.kompan", today=date(2026, 12, 4))],
                         ["2026-12-02", "2026-12-03"])
        self.assertEqual([x["day"] for x in self.written()], ["2026-12-01", "2026-12-02", "2026-12-03"])

    def test_agents_counted_apart(self):
        record(self.data, "user.kompan", today=date(2026, 12, 2))
        [creator] = record(self.data, "user.creator", today=date(2026, 12, 2))
        self.assertNotIn("quality", creator)  # Kompan's numbers only

    def test_skills_apart_and_nothing_twice(self):
        """#169: Listy, Wiersze and Gry from their own session logs; user.kompan stays the conversation."""
        for folder, model in (("listy", "claude-sonnet-5-5"), ("pisanie_wierszy", "claude-opus-5-5"),
                              ("gry", "claude-opus-5-5")):
            log = self.data / folder / "s1" / "log.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(entry("ai_odpowiedz", "2026-12-01T18:00:00+00:00", cel=folder, model=model,
                                 tokeny=TOKENS) + "\n", encoding="utf-8")
        (self.data / "listy" / "odlozony.json").write_text("{}", encoding="utf-8")  # not a session
        [conversation] = record(self.data, "user.kompan", today=date(2026, 12, 2))
        [letters] = record(self.data, "user.kompan.listy", today=date(2026, 12, 2))
        [poems] = record(self.data, "user.kompan.wiersze", today=date(2026, 12, 2))
        [games] = record(self.data, "user.kompan.gry", today=date(2026, 12, 2))
        self.assertEqual(conversation["runs"], 2)  # as before: the conversation's answers only
        self.assertEqual((letters["runs"], letters["model"], letters["day"]), (1, "claude-sonnet-5-5", "2026-12-01"))
        self.assertEqual((poems["runs"], poems["model"]), (1, "claude-opus-5-5"))
        self.assertNotIn("quality", poems)
        self.assertEqual((games["runs"], games["model"]), (1, "claude-opus-5-5"))
        # Each agent once per day, in the same file
        self.assertEqual(record(self.data, "user.kompan.wiersze", today=date(2026, 12, 2)), [])
        self.assertEqual(sorted(x["agent"] for x in self.written()),
                         ["user.kompan", "user.kompan.gry", "user.kompan.listy", "user.kompan.wiersze"])

    def test_old_lines_without_quality_still_count(self):
        old = {"agent": "user.kompan", "time": "2026-12-01T20:10:00Z", "model": "claude-opus-5-5", "tokens": {},
               "usd": 0.1, "runs": 2, "done": "2 odpowiedzi AI", "session": None, "day": "2026-12-01"}
        (self.data / FILE).write_text(json.dumps(old) + "\n", encoding="utf-8")
        self.assertEqual([x["day"] for x in record(self.data, "user.kompan", today=date(2026, 12, 3))],
                         ["2026-12-02"])

    def test_no_answers_no_file(self):
        empty = Path(tempfile.mkdtemp())
        self.assertEqual(record(empty, "user.creator", today=date(2026, 12, 2)), [])
        self.assertFalse((empty / FILE).exists())


if __name__ == "__main__":
    unittest.main()
