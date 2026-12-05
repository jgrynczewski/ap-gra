"""tools/koszty_kompana.py: the cost of Kompan's answers from made-up logs."""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.koszty_kompana import breakdown, show  # noqa: E402


def entry(kind, time, **data):
    return json.dumps({"czas": time, "rodzaj": kind, **data})


class BreakdownTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        log = self.data / "rozmowy" / "r1" / "log.jsonl"
        log.parent.mkdir(parents=True)
        tokens = {"wejscie": 100, "wyjscie": 1000, "z_pamieci": 20000, "do_pamieci": 500}
        expired = {**tokens, "z_pamieci": 0, "do_pamieci": 20000}
        log.write_text("\n".join([
            entry("ai_odpowiedz", "2026-12-01T20:00:00+00:00", cel="rozmowa", model="claude-opus-5-5", tokeny=tokens),
            entry("ai_odpowiedz", "2026-12-01T20:10:00+00:00", cel="rozmowa", model="claude-opus-5-5", tokeny=expired),
            entry("odpowiedz_ai_pominieta", "2026-12-01T20:11:00+00:00", powod="użytkownik wrócił"),
            entry("ai_odpowiedz", "2026-12-01T23:30:00+00:00", cel="streszczenie", model="claude-opus-5-5",
                  tokeny=tokens),  # 00:30 in Poland - the next day
            entry("odpowiedz_uzytkownika", "2026-12-01T20:12:00+00:00", numer=1, tekst="Tak"),
        ]) + "\n", encoding="utf-8")

    def test_per_day_and_purpose(self):
        result = breakdown(self.data)
        self.assertEqual(list(result), ["2026-12-01", "2026-12-02"])
        talk = result["2026-12-01"]["cele"]["rozmowa"]
        self.assertEqual((talk["odpowiedzi"], talk["srednio_wyjscie"], talk["duzy_zapis_pamieci"]), (2, 1000, 1))
        # Opus 5.5: 2x (100 in, 1000 out) + 20000 read + 20500 written
        usd = (200 * 4 + 2000 * 20 + 20000 * 0.2 + 20500 * 5) / 1_000_000
        self.assertAlmostEqual(talk["usd"], round(usd, 4))
        self.assertEqual(result["2026-12-01"]["zdarzenia"]["pominiete"], 1)
        self.assertIn("streszczenie", result["2026-12-02"]["cele"])
        self.assertIn("rozmowa", show(result))

    def test_days_chosen(self):
        self.assertEqual(list(breakdown(self.data, since=date(2026, 12, 2))), ["2026-12-02"])
        self.assertEqual(show(breakdown(self.data, until=date(2026, 11, 30))), "Brak odpowiedzi AI w tym okresie.")


if __name__ == "__main__":
    unittest.main()
