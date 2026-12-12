"""tools/import_wierszy.py on made-up conversations, with a fake AI."""

import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.log import Log  # noqa: E402
from kompan.wiersze import Poems  # noqa: E402
from kreator.ai import AI  # noqa: E402
from test_kreator import FakeClient  # noqa: E402
from tools import import_wierszy  # noqa: E402

RAIN_1 = "Deszcz stuka w okno\ncicho i długo"
RAIN_2 = "Deszcz stuka w szybę\ncicho i długo\n\na ja czekam"
SEA = "Morze szumi\nfala wraca"


def answer(text, passed="", poem=None):
    return json.dumps({"wypowiedz": text, "opcje": ["Tak", "Nie"], "przekaz": {"tresc": passed},
                       "wiersz": {"tytul": (poem or ("", ""))[0], "tekst": (poem or ("", ""))[1]}},
                      ensure_ascii=False)


def conversation(data, cid, day, *answers):
    path = data / "rozmowy" / cid / "log.jsonl"
    path.parent.mkdir(parents=True)
    lines = [{"czas": f"{day}T18:00:00.000+00:00", "rodzaj": "start"}]
    lines += [{"czas": f"{day}T18:01:00.000+00:00", "rodzaj": "ai_odpowiedz", "cel": "rozmowa", "odpowiedz": a}
              for a in answers]
    lines.append({"czas": f"{day}T18:02:00.000+00:00", "rodzaj": "ai_odpowiedz", "cel": "streszczenie",
                  "odpowiedz": json.dumps({"streszczenie": "Pisali wiersz."})})
    path.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines), encoding="utf-8")


def found(*poems):
    """The AI's answer: poems as (title, [(nr, text), ...])."""
    return {"wiersze": [{"tytul": title, "wersje": [{"nr": n, "tekst": t} for n, t in versions]}
                        for title, versions in poems]}


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp())
        conversation(self.data, "stara", "2026-11-10", answer("Za wcześnie"))
        conversation(self.data, "r1", "2026-11-21", answer("Napiszmy coś."),
                     answer("Pierwsza wersja:\n" + RAIN_1), answer("Poprawiony:", passed=RAIN_2))
        conversation(self.data, "r2", "2026-11-25", answer("O morzu?", poem=("Morze", SEA)))
        self.output = []

    def main(self, *args, client=None, confirm="tak"):
        ai = AI(client=client or FakeClient(), model="claude-haiku-5-5")
        return import_wierszy.main(["--model", "claude-haiku-5-5", *args], ask=lambda prompt: confirm, ai=ai,
                                   data=self.data, out=self.output.append)

    def test_what_goes_to_the_ai(self):
        todo = import_wierszy.conversations(self.data, date(2026, 11, 20))
        self.assertEqual([c["id"] for c in todo], ["r1", "r2"])  # the old one left out
        self.assertEqual(todo[0]["teksty"], ["Napiszmy coś.", "Pierwsza wersja:\n" + RAIN_1, "Poprawiony:", RAIN_2])
        self.assertEqual(todo[1]["teksty"], ["O morzu?", SEA])  # the summary is not the AI's speech

    def test_estimate_only_without_wyslij(self):
        client = FakeClient()
        self.assertEqual(self.main(client=client), 0)
        self.assertEqual(client.calls, [])
        self.assertIn("Nic nie wysłane. Żeby wysłać: --wyslij", self.output)
        self.assertTrue(any(line.startswith("Szacunek claude-haiku-5-5") for line in self.output))

    def test_nothing_sent_without_tak(self):
        client = FakeClient()
        self.main("--wyslij", client=client, confirm="nie")
        self.assertEqual(client.calls, [])
        self.assertFalse((self.data / "wiersze").exists())

    def test_over_the_limit_nothing_sent(self):
        client = FakeClient()
        self.assertEqual(self.main("--wyslij", "--limit-usd", "0.000001", client=client), 1)
        self.assertEqual(client.calls, [])

    def test_import_last_version_and_date(self):
        client = FakeClient(found(("Deszcz", [(4, RAIN_2), (2, RAIN_1)])), found(("Morze", [(2, SEA)])))
        self.main("--wyslij", client=client)
        self.assertIn("[2]\nPierwsza wersja:", client.calls[0]["messages"][0]["content"])
        poems = Poems(self.data).all()
        self.assertEqual([(p["tytul"], p["tekst"], [v["tekst"] for v in p["wersje"]], p["utworzono"][:10], p["rozmowa"])
                          for p in poems],
                         [("Morze", SEA, [], "2026-11-25", "r2"), ("Deszcz", RAIN_2, [RAIN_1], "2026-11-21", "r1")])

    def test_again_no_duplicates_no_cost(self):
        self.main("--wyslij", client=FakeClient(found(("Deszcz", [(4, RAIN_2)])), found()))
        client = FakeClient()
        self.main("--wyslij", client=client)
        self.assertEqual(client.calls, [])
        self.assertEqual(len(Poems(self.data).all()), 1)

    def test_removed_or_saved_poem_not_added(self):
        poems = Poems(self.data)
        saved, _ = poems.save("Morze", SEA, "r2")  # saved in the conversation already (the poem field)
        rain = poems.add_old("Deszcz", [RAIN_2], "2026-11-21T18:00:00+00:00", "inna")
        poems.remove(rain["id"])  # removed by the user
        self.main("--wyslij", client=FakeClient(found(("Deszcz", [(4, RAIN_2)])), found(("Morze", [(2, SEA)]))))
        self.assertEqual([p["id"] for p in Poems(self.data).all()], [saved["id"]])
        self.assertTrue(self.output[-1].startswith("Gotowe: 2 rozmów, 0 nowych wierszy, 2 już było"))

    def test_ai_error_leaves_the_conversation_for_later(self):
        self.main("--wyslij", client=FakeClient(RuntimeError("sieć"), found()))
        self.assertEqual(list(json.loads((self.data / "wiersze_import.json").read_text(encoding="utf-8"))), ["r2"])
        self.assertTrue(Log(self.data / "wiersze_import.jsonl").entries())


if __name__ == "__main__":
    unittest.main()
