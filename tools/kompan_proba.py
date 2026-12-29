"""Trying Kompan's skills in a terminal, without AP and without Docker, on made-up data.

    python -m tools.kompan_proba poeta | biograf | nauczyciel | rozmowa  [--model NAME] [--limit-usd 1]

Needs ANTHROPIC_API_KEY (a key of its own for tests: every answer costs) and
`pip install anthropic tzdata`. The data go to dane-kompan-proba/ (not in git);
never the real dane-kompan/. Type the number of a button, "w" - WRÓĆ, "k" - end.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kompan.rozmowa import Kompan
from kompan.skills import SkillSettings
from kompan.skills.session import END
from kreator.ai import AI, configured

DATA = Path(__file__).resolve().parent.parent / "dane-kompan-proba"
WORK = {"poeta": "wiersze", "biograf": "biograf", "nauczyciel": "nauczyciel", "rozmowa": "rozmowa"}

# Everything here is made up: nobody's life and nobody's poems
NOTES = ("Osoba testowa, zmyślona: Tymon, 40 lat, mężczyzna. Mieszka w Zmyślonkach nad jeziorem. "
         "Lubi stare radia, szachy i burze. Ma kota o imieniu Bemol.")
OWN = {"radio.txt": "Radio\nW skrzynce po dziadku\nmieszka cudzy głos.\nKręcę gałką powoli,\nżeby go nie spłoszyć."}
TOGETHER = [("Bemol", "Kot śpi na parapecie,\nna dworze pada śnieg.\n\nKtóre z nas dwóch\npilnuje dziś domu?"),
            ("Szach", "Goniec stoi na skos\nod wszystkiego, co proste.")]


def prepare(data: Path) -> None:
    """The made-up person, once."""
    if (data / "notatki_startowe.txt").exists():
        return
    (data / "wlasne_wiersze").mkdir(parents=True, exist_ok=True)
    (data / "notatki_startowe.txt").write_text(NOTES, encoding="utf-8")
    for name, text in OWN.items():
        (data / "wlasne_wiersze" / name).write_text(text, encoding="utf-8")
    from kompan.wiersze import Poems

    for title, text in TOGETHER:
        Poems(data).save(title, text, "zmyslona")


def build(data: Path, ai: AI, limit: float) -> Kompan:
    prepare(data)
    settings = SkillSettings(ai.model, ai.effort)
    return Kompan(data, ai, limit=limit, run=lambda work: work(), poems_settings=settings, read_earlier_poems=True,
                  biographer_settings=settings, teacher_settings=settings)


def play(kompan: Kompan, skill: str, read=input, write=print) -> None:
    session = kompan.skills.get(WORK[skill]).start()
    while True:
        session = session.active()
        view = session.view()
        if view["status"] == END:
            write("\n[Koniec sesji]")
            break
        if view["status"] in ("blad", "limit"):
            write(f"\n[{view['status']}] Szczegóły: {session.directory / 'log.jsonl'}")
            break
        buttons = view["opcje"] + view["stale"]
        write(f"\n{view['tekst']}\n")
        for button in buttons:
            write(f"  {button['numer']}. {button['tekst']}")
        chosen = read("> ").strip().lower()
        if chosen == "k":
            break
        if chosen == "w" and view["mozna_wrocic"]:
            session.back()
        elif chosen.isdigit() and 1 <= int(chosen) <= len(buttons):
            session.answer(int(chosen))
        else:
            write("Wpisz numer przycisku, w (wróć) albo k (koniec).")
    write(f"[Koszt dzisiaj: {kompan.costs.today():.3f} USD]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Próba umiejętności Kompana na zmyślonych danych")
    parser.add_argument("umiejetnosc", choices=list(WORK))
    parser.add_argument("--model", default="claude-sonnet-5-5")
    parser.add_argument("--limit-usd", type=float, default=1.0, help="dzienny limit kosztów próby")
    args = parser.parse_args()
    if not configured():
        sys.exit("Brak klucza: ustaw ANTHROPIC_API_KEY.")
    play(build(DATA, AI(model=args.model, effort="medium"), args.limit_usd), args.umiejetnosc)


if __name__ == "__main__":
    main()
