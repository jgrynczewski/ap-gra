"""Daily counters of the AI agents of this computer (ablelab-plany #49).

One JSON line per agent and Polish day in <data>/liczniki.jsonl, in the
format of the work loop's counters (ablelab-plany petla/liczniki.jsonl):

    {"agent": "user.kompan", "time": "2026-12-08T21:40:12Z", "model": "claude-opus-5-5",
     "tokens": {"input": ..., "output": ..., "cache_read": ..., "cache_write": ...},
     "usd": 1.23, "runs": 42, "done": "42 odpowiedzi AI", "session": null, "day": "2026-12-08"}

"time" is the last AI answer of that day, "runs" the number of AI answers.
Numbers only, from the AI answers in the conversation logs - the same source
as tools/koszty_kompana.py, not counted a second time; nothing from the
conversations. Only finished days, each once; nothing is sent anywhere.

Kompan and the creator write it themselves (a thread in kompan/app.py and
kreator/app.py, checked every hour). By hand:

    docker exec ap-gra-kompan python -m tools.liczniki user.kompan
    docker exec ap-gra-kreator python -m tools.liczniki user.creator
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.log import Log  # noqa: E402
from kompan.koszty import SEARCH_PRICE, ZONE, cost  # noqa: E402
from tools.koszty_kompana import ANSWERS, day_of  # noqa: E402

FILE = "liczniki.jsonl"
EVERY = 3600  # seconds between the checks of the thread
# The log's token fields -> the counter's (petla/liczniki.jsonl)
TOKENS = {"wejscie": "input", "wyjscie": "output", "z_pamieci": "cache_read", "do_pamieci": "cache_write"}


def day_totals(data: Path, since: date | None = None) -> dict[str, dict]:
    """{day: {"models": Counter, "tokens": {...}, "usd", "runs", "last"}} for
    the days after `since`, from data/rozmowy/*/log.jsonl."""
    days: dict[str, dict] = {}
    start = since and datetime.combine(since + timedelta(days=1), datetime.min.time(), ZONE).timestamp()
    for path in sorted((data / "rozmowy").glob("*/log.jsonl")):
        if start and path.stat().st_mtime < start:
            continue  # the logs are only appended to: nothing after `since`
        for entry in Log(path).entries():
            tokens = entry.get("tokeny")
            if entry.get("rodzaj") not in ANSWERS or not tokens:
                continue
            day = day_of(entry)
            if since and day <= since:
                continue
            totals = days.setdefault(day.isoformat(), {"models": Counter(), "tokens": dict.fromkeys(TOKENS.values(), 0),
                                                       "usd": 0.0, "runs": 0, "last": entry["czas"]})
            model = entry.get("model") or "?"
            totals["models"][model] += 1
            for field, key in TOKENS.items():
                totals["tokens"][key] += tokens.get(field) or 0
            totals["usd"] += (cost(model, SimpleNamespace(input_tokens=tokens.get("wejscie") or 0,
                                                          output_tokens=tokens.get("wyjscie") or 0,
                                                          cache_creation_input_tokens=tokens.get("do_pamieci") or 0,
                                                          cache_read_input_tokens=tokens.get("z_pamieci") or 0))
                              + (entry.get("wyszukiwania") or 0) * SEARCH_PRICE)
            totals["runs"] += 1
            totals["last"] = max(totals["last"], entry["czas"])
    return days


def line(agent: str, day: str, totals: dict) -> dict:
    last = datetime.fromisoformat(totals["last"]).astimezone(timezone.utc)
    return {"agent": agent, "time": last.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "model": ", ".join(model for model, _ in totals["models"].most_common()),
            "tokens": totals["tokens"], "usd": round(totals["usd"], 4), "runs": totals["runs"],
            "done": f"{totals['runs']} odpowiedzi AI", "session": None, "day": day}


def last_day(path: Path, agent: str) -> date | None:
    days = [e["day"] for e in Log(path).entries() if e.get("agent") == agent and e.get("day")]
    return date.fromisoformat(max(days)) if days else None


def record(data: Path, agent: str, today: date | None = None) -> list[dict]:
    """Appends the finished days not written yet (the first time: all of
    them); returns the new lines."""
    path = data / FILE
    today = today or datetime.now(ZONE).date()
    since = last_day(path, agent)
    if since is not None and since >= today - timedelta(days=1):
        return []  # yesterday is already there - no need to read the logs
    lines = [line(agent, day, totals) for day, totals in sorted(day_totals(data, since).items())
             if date.fromisoformat(day) < today]
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            for entry in lines:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    return lines


def forever(data: Path, agent: str, every: int = EVERY) -> None:
    """The thread of the app: yesterday is written soon after midnight."""
    while True:
        try:
            record(data, agent)
        except Exception as error:  # noqa: BLE001 - the counters never stop the app
            print(f"liczniki: {type(error).__name__}: {error}", flush=True)
        time.sleep(every)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("agent", choices=("user.kompan", "user.creator"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    data = Path(os.environ.get("AP_KOMPAN_DATA", root / "dane-kompan")) if args.agent == "user.kompan" \
        else Path(os.environ.get("AP_GRA_DATA", root / "dane"))
    for entry in record(data, args.agent):
        print(json.dumps(entry, ensure_ascii=False))


if __name__ == "__main__":
    main()
