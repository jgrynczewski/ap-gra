"""Daily counters of the AI agents of this computer (ablelab-plany #49).

One JSON line per agent and Polish day in <data>/liczniki.jsonl, in the
format of the work loop's counters (ablelab-plany petla/liczniki.jsonl):

    {"agent": "user.kompan", "time": "2026-12-08T21:40:12Z", "model": "claude-opus-5-5",
     "tokens": {"input": ..., "output": ..., "cache_read": ..., "cache_write": ...},
     "usd": 1.23, "runs": 42, "done": "42 odpowiedzi AI", "session": null, "day": "2026-12-08"}

"time" is the last AI answer of that day, "runs" the number of AI answers.
Kompan's line has one more field, "quality" (ablelab-plany #74), to compare
models: the mean cost of an answer, the answers wasted (rejected, dropped
after WRÓĆ, stopped) and what they cost, the conversations of the day and
their mean steps (user's choices), the ones stopped by the daily limit and
the messages sent. Older lines have no "quality" and stay as they are.
Numbers only, from the AI answers in the conversation logs - the same source
as tools/koszty_kompana.py, not counted a second time; nothing from the
conversations. Only finished days, each once; nothing is sent anywhere.

Kompan's skills have lines of their own (ablelab-plany #169), from the logs of
their sessions: "user.kompan.listy" (listy/*/log.jsonl) and
"user.kompan.wiersze" (pisanie_wierszy/*/log.jsonl), "user.kompan.gry" (gry/*/log.jsonl:
the conversation about the idea, #170; making the game stays "user.creator"). "user.kompan" is the
conversation only (rozmowy/*/log.jsonl), as it always was: no answer is
counted twice, so the lines add up to all of Kompan.

Kompan and the creator write it themselves (a thread in kompan/app.py and
kreator/app.py, checked every hour). By hand:

    docker exec ap-gra-kompan python -m tools.liczniki user.kompan
    docker exec ap-gra-kompan python -m tools.liczniki user.kompan.wiersze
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
from tools.koszty_kompana import ANSWERS, EVENTS, day_of  # noqa: E402

FILE = "liczniki.jsonl"
EVERY = 3600  # seconds between the checks of the thread
# The log's token fields -> the counter's (petla/liczniki.jsonl)
TOKENS = {"wejscie": "input", "wyjscie": "output", "z_pamieci": "cache_read", "do_pamieci": "cache_write"}
# Wasted answers (tools/koszty_kompana.py EVENTS) -> the counter's
WASTED = {"odrzucone": "rejected", "pominiete": "dropped", "przerwane": "stopped"}
CHOICE, DAILY_LIMIT, SENT = "odpowiedz_uzytkownika", "limit_dzienny", "wiadomosc_do_wysylki"
# Where an agent's session logs are (in its data directory); the rest: "rozmowy"
SESSIONS = {"user.kompan.listy": "listy", "user.kompan.wiersze": "pisanie_wierszy", "user.kompan.gry": "gry"}
KOMPAN = ("user.kompan", *SESSIONS)  # what Kompan writes (kompan/app.py)


def answer_usd(entry: dict) -> float:
    """What one logged AI answer cost, with its web searches."""
    tokens = entry.get("tokeny") or {}
    return (cost(entry.get("model") or "?", SimpleNamespace(input_tokens=tokens.get("wejscie") or 0,
                                                             output_tokens=tokens.get("wyjscie") or 0,
                                                             cache_creation_input_tokens=tokens.get("do_pamieci") or 0,
                                                             cache_read_input_tokens=tokens.get("z_pamieci") or 0))
            + (entry.get("wyszukiwania") or 0) * SEARCH_PRICE)


def new_quality() -> dict:
    return {"wasted": dict.fromkeys(WASTED.values(), 0), "wasted_usd": 0.0, "choices": 0,
            "conversations": set(), "limited": set(), "messages_sent": 0}


def day_totals(data: Path, since: date | None = None, sessions: str = "rozmowy") -> dict[str, dict]:
    """{day: {"models": Counter, "tokens": {...}, "usd", "runs", "last", "quality": {...}}}
    for the days after `since`, from data/<sessions>/*/log.jsonl."""
    days: dict[str, dict] = {}
    quality: dict[str, dict] = {}
    start = since and datetime.combine(since + timedelta(days=1), datetime.min.time(), ZONE).timestamp()
    for path in sorted((data / sessions).glob("*/log.jsonl")):
        if start and path.stat().st_mtime < start:
            continue  # the logs are only appended to: nothing after `since`
        last_usd = 0.0  # the last AI answer: what a rejected or dropped one cost
        for entry in Log(path).entries():
            kind = entry.get("rodzaj")
            tokens = entry.get("tokeny")
            if kind not in ANSWERS and kind not in EVENTS and kind not in (CHOICE, DAILY_LIMIT, SENT):
                continue
            usd = answer_usd(entry) if kind in ANSWERS and tokens else 0.0
            if kind == "ai_odpowiedz":
                last_usd = usd
            day = day_of(entry)
            if since and day <= since:
                continue
            q = quality.setdefault(day.isoformat(), new_quality())
            if kind in EVENTS:
                q["wasted"][WASTED[EVENTS[kind]]] += 1
                # A dropped stream is paid as "ai_przerwane" (with the event "przerwana" after it)
                if kind == "ai_przerwane":
                    q["wasted_usd"] += usd
                elif not entry.get("przerwana"):
                    q["wasted_usd"] += last_usd
            elif kind == CHOICE:
                q["choices"] += 1
                q["conversations"].add(path.parent.name)
            elif kind == DAILY_LIMIT:
                q["limited"].add(path.parent.name)
            elif kind == SENT:
                q["messages_sent"] += 1
            if kind not in ANSWERS or not tokens:
                continue
            totals = days.setdefault(day.isoformat(), {"models": Counter(), "tokens": dict.fromkeys(TOKENS.values(), 0),
                                                       "usd": 0.0, "runs": 0, "last": entry["czas"]})
            model = entry.get("model") or "?"
            totals["models"][model] += 1
            for field, key in TOKENS.items():
                totals["tokens"][key] += tokens.get(field) or 0
            totals["usd"] += usd
            totals["runs"] += 1
            totals["last"] = max(totals["last"], entry["czas"])
    for day, totals in days.items():
        totals["quality"] = quality[day]
    return days


def quality_field(totals: dict) -> dict:
    """Numbers only: nothing of what was said or written."""
    q = totals["quality"]
    conversations = len(q["conversations"])
    return {"usd_per_answer": round(totals["usd"] / totals["runs"], 4) if totals["runs"] else 0.0,
            "wasted": q["wasted"], "wasted_usd": round(q["wasted_usd"], 4),
            "conversations": conversations,
            "steps_per_conversation": round(q["choices"] / conversations, 1) if conversations else 0.0,
            "stopped_by_limit": len(q["limited"]), "messages_sent": q["messages_sent"]}


def line(agent: str, day: str, totals: dict) -> dict:
    last = datetime.fromisoformat(totals["last"]).astimezone(timezone.utc)
    result = {"agent": agent, "time": last.strftime("%Y-%m-%dT%H:%M:%SZ"),
              "model": ", ".join(model for model, _ in totals["models"].most_common()),
              "tokens": totals["tokens"], "usd": round(totals["usd"], 4), "runs": totals["runs"],
              "done": f"{totals['runs']} odpowiedzi AI", "session": None, "day": day}
    if agent == "user.kompan":
        result["quality"] = quality_field(totals)
    return result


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
    totals_by_day = day_totals(data, since, SESSIONS.get(agent, "rozmowy"))
    lines = [line(agent, day, totals) for day, totals in sorted(totals_by_day.items())
             if date.fromisoformat(day) < today]
    if lines:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            for entry in lines:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
    return lines


def forever(data: Path, agents: str | tuple[str, ...], every: int = EVERY) -> None:
    """The thread of the app: yesterday is written soon after midnight."""
    while True:
        for agent in (agents,) if isinstance(agents, str) else agents:
            try:
                record(data, agent)
            except Exception as error:  # noqa: BLE001 - the counters never stop the app
                print(f"liczniki: {agent}: {type(error).__name__}: {error}", flush=True)
        time.sleep(every)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("agent", choices=(*KOMPAN, "user.creator"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    data = Path(os.environ.get("AP_KOMPAN_DATA", root / "dane-kompan")) if args.agent in KOMPAN \
        else Path(os.environ.get("AP_GRA_DATA", root / "dane"))
    for entry in record(data, args.agent):
        print(json.dumps(entry, ensure_ascii=False))


if __name__ == "__main__":
    main()
