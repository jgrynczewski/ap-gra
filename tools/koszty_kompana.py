"""Where Kompan's money goes, from the conversation logs (read only).

Every AI answer is logged with its tokens (kreator/ai.py: "ai_odpowiedz",
and "ai_przerwane" for a stream closed after WRÓĆ). Per Polish day and per
purpose ("rozmowa", "streszczenie"): how many answers, the mean tokens of
each kind, how often the cache was written anew (a big "do_pamieci" - the
cache expired), what it cost, and how many answers were rejected, dropped
after WRÓĆ or stopped. Numbers only, no text of the conversations.

On the AP computer:

    docker exec ap-gra-kompan python -m tools.koszty_kompana
    docker exec ap-gra-kompan python -m tools.koszty_kompana --od 2026-11-30 --do 2026-12-03
    docker exec ap-gra-kompan python -m tools.koszty_kompana --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.log import Log  # noqa: E402
from kompan.koszty import ZONE, cost  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("AP_KOMPAN_DATA", ROOT / "dane-kompan"))
BIG_WRITE = 5000  # tokens written to the cache at once - the cache was (re)built
ANSWERS = ("ai_odpowiedz", "ai_przerwane")
EVENTS = {"odpowiedz_ai_odrzucona": "odrzucone", "odpowiedz_ai_pominieta": "pominiete", "ai_przerwane": "przerwane"}
FIELDS = ("wejscie", "wyjscie", "z_pamieci", "do_pamieci")


def day_of(entry: dict) -> date:
    return datetime.fromisoformat(entry["czas"]).astimezone(ZONE).date()


def breakdown(data: Path, since: date | None = None, until: date | None = None) -> dict:
    """{day: {"zdarzenia": {...}, "cele": {purpose: {...}}}} - days as ISO strings, oldest first."""
    days: dict[str, dict] = defaultdict(lambda: {"zdarzenia": dict.fromkeys(EVENTS.values(), 0),
                                                 "cele": defaultdict(list)})
    for path in sorted((data / "rozmowy").glob("*/log.jsonl")):
        for entry in Log(path).entries():
            kind = entry.get("rodzaj")
            if kind not in ANSWERS and kind not in EVENTS:
                continue
            day = day_of(entry)
            if (since and day < since) or (until and day > until):
                continue
            stats = days[day.isoformat()]
            if kind in EVENTS:
                stats["zdarzenia"][EVENTS[kind]] += 1
            if kind in ANSWERS and entry.get("tokeny"):
                stats["cele"][entry.get("cel", "?")].append((entry.get("model", ""), entry["tokeny"]))
    return {day: {"zdarzenia": stats["zdarzenia"],
                  "cele": {purpose: summary(answers) for purpose, answers in sorted(stats["cele"].items())}}
            for day, stats in sorted(days.items())}


def summary(answers: list[tuple[str, dict]]) -> dict:
    count = len(answers)
    totals = {field: sum(tokens.get(field) or 0 for _, tokens in answers) for field in FIELDS}
    usd = sum(cost(model, SimpleNamespace(input_tokens=t.get("wejscie") or 0, output_tokens=t.get("wyjscie") or 0,
                                          cache_creation_input_tokens=t.get("do_pamieci") or 0,
                                          cache_read_input_tokens=t.get("z_pamieci") or 0))
              for model, t in answers)
    return {"odpowiedzi": count, **{f"srednio_{field}": round(totals[field] / count) for field in FIELDS},
            "duzy_zapis_pamieci": sum((t.get("do_pamieci") or 0) >= BIG_WRITE for _, t in answers),
            "usd": round(usd, 4), "centy_na_odpowiedz": round(100 * usd / count, 2)}


def show(result: dict) -> str:
    lines = []
    for day, stats in result.items():
        events = stats["zdarzenia"]
        lines.append(f"{day}  odrzucone {events['odrzucone']}, pominięte po WRÓĆ {events['pominiete']}, "
                     f"przerwane {events['przerwane']}")
        for purpose, s in stats["cele"].items():
            lines.append(f"  {purpose:<13} {s['odpowiedzi']:>4} odp.  {s['usd']:>7.2f} $  "
                         f"{s['centy_na_odpowiedz']:>5.2f} c/odp.  średnio: wejście {s['srednio_wejscie']}, "
                         f"wyjście {s['srednio_wyjscie']}, z pamięci {s['srednio_z_pamieci']}, "
                         f"do pamięci {s['srednio_do_pamieci']}; duży zapis pamięci: {s['duzy_zapis_pamieci']}")
    return "\n".join(lines) or "Brak odpowiedzi AI w tym okresie."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--od", type=date.fromisoformat, help="pierwszy dzień (RRRR-MM-DD)")
    parser.add_argument("--do", type=date.fromisoformat, help="ostatni dzień (RRRR-MM-DD)")
    parser.add_argument("--json", action="store_true", help="wynik jako JSON")
    args = parser.parse_args()
    result = breakdown(DATA, args.od, args.do)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else show(result))


if __name__ == "__main__":
    main()
