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
            entry("ai_zapytanie", "2026-12-01T19:59:00+00:00", cel="rozmowa", zapytanie={"messages": []}),
            entry("ai_odpowiedz", "2026-12-01T20:00:00+00:00", cel="rozmowa", model="claude-opus-5-5",
                  odpowiedz="tekst", tokeny=TOKENS),
            entry("ai_odpowiedz", "2026-12-01T20:10:00+00:00", cel="szukanie", model="claude-sonnet-5-5",
                  tokeny=TOKENS, wyszukiwania=2),
            entry("ai_przerwane", "2026-12-01T20:11:00+00:00", cel="rozmowa", tokeny=None),
            entry("ai_odpowiedz", "2026-12-01T23:30:00+00:00", cel="streszczenie", model="claude-opus-5-5",
                  tokeny=TOKENS),  # 00:30 in Poland - the next day
            entry("ai_odpowiedz", "2026-12-03T10:00:00+00:00", cel="rozmowa", model="claude-opus-5-5",
                  tokeny=TOKENS),  # today: not finished yet
        ]) + "\n", encoding="utf-8")

    def written(self):
        return [json.loads(x) for x in (self.data / FILE).read_text(encoding="utf-8").splitlines()]

    def test_finished_days_in_the_loop_format(self):
        lines = record(self.data, "user.kompan", today=date(2026, 12, 3))
        self.assertEqual([x["day"] for x in lines], ["2026-12-01", "2026-12-02"])
        first = lines[0]
        self.assertEqual(set(first), {"agent", "time", "model", "tokens", "usd", "runs", "done", "session", "day"})
        self.assertEqual((first["agent"], first["time"], first["runs"], first["session"]),
                         ("user.kompan", "2026-12-01T20:10:00Z", 2, None))
        self.assertEqual(first["tokens"], {"input": 200, "output": 2000, "cache_read": 40000, "cache_write": 1000})
        self.assertEqual(first["model"], "claude-opus-5-5, claude-sonnet-5-5")
        opus = (100 * 4 + 1000 * 20 + 20000 * 0.2 + 500 * 5) / 1_000_000
        sonnet = (100 * 2 + 1000 * 10 + 20000 * 0.1 + 500 * 2.5) / 1_000_000
        self.assertAlmostEqual(first["usd"], round(opus + sonnet + 2 * 0.01, 4))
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
        self.assertEqual(len(record(self.data, "user.creator", today=date(2026, 12, 2))), 1)

    def test_no_answers_no_file(self):
        empty = Path(tempfile.mkdtemp())
        self.assertEqual(record(empty, "user.creator", today=date(2026, 12, 2)), [])
        self.assertFalse((empty / FILE).exists())


if __name__ == "__main__":
    unittest.main()
