"""What the AI costs per day, counted from the tokens of every answer.

One line per AI answer in koszty.jsonl (engine/log.py). The day is the Polish
one, so the limit resets at midnight for the user. The API console stays the
source of truth for the bill; this is only for the daily limit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from engine.log import Log

ZONE = ZoneInfo("Europe/Warsaw")
MILLION = 1_000_000

# USD per million tokens: input, output, cache write (5 minutes), cache read
# (platform.claude.com/docs/en/about-claude/pricing, 2026-11-08)
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 5.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
# An unknown model (e.g. a server-side fallback) counts at the highest price:
# better to stop a little early than to pass the limit
UNKNOWN_PRICE = (10.0, 50.0, 12.50, 1.0)
# USD per web search, on top of the tokens of the results
# (platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool, 2026-12-03)
SEARCH_PRICE = 0.01


def searches(usage) -> int:
    """Web searches made in one answer (usage.server_tool_use)."""
    return getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0


def cost(model: str, usage) -> float:
    """USD of one answer. usage: input_tokens, output_tokens and optionally
    cache_creation_input_tokens, cache_read_input_tokens."""
    prices = PRICES.get(model, UNKNOWN_PRICE)
    amounts = (usage.input_tokens, usage.output_tokens,
               getattr(usage, "cache_creation_input_tokens", 0) or 0,
               getattr(usage, "cache_read_input_tokens", 0) or 0)
    return (sum(price * amount for price, amount in zip(prices, amounts)) / MILLION
            + searches(usage) * SEARCH_PRICE)


class Costs:
    def __init__(self, path: Path, limit: float, now=lambda: datetime.now(timezone.utc)):
        self.log = Log(path)
        self.limit = limit
        self.now = now

    def add(self, model: str, usage) -> None:
        found = searches(usage)
        self.log.write("koszt", model=model, usd=round(cost(model, usage), 6),
                       **({"wyszukiwania": found} if found else {}))

    def _today(self) -> list[dict]:
        day = self.now().astimezone(ZONE).date()
        return [e for e in self.log.entries() if datetime.fromisoformat(e["czas"]).astimezone(ZONE).date() == day]

    def today(self) -> float:
        return sum(e["usd"] for e in self._today())

    def searches_today(self) -> int:
        """AI answers with a web search today - one per search the user chose."""
        return sum(1 for e in self._today() if e.get("wyszukiwania"))

    def over_limit(self) -> bool:
        return self.today() >= self.limit

    def answers_left(self, recent: int = 10) -> int | None:
        """About how many AI answers are left today, from the mean of the
        recent ones today; None - no answers today yet (nothing to estimate)."""
        today = [e["usd"] for e in self._today()]
        if not today:
            return None
        mean = sum(today[-recent:]) / len(today[-recent:])
        if mean <= 0:
            return None
        return max(0, int((self.limit - sum(today)) / mean))
