"""What the code knows for sure, apart from the memory (docs/kompan.md -> Pamięć).

The notes and the summary are memories: they get old ("the letter waits until
X is on the list" stays after X is added). The state is what the code knows
now: who is on the list, which messages went out. The AI gets the state apart
from the memory, with the rule that the state wins.

At the start of a conversation the AI also hears what changed since the last
one. A snapshot of the state is kept in stan_migawka.json and saved after the
first answer of a conversation (what the AI was told). Every source of the
state is one Source - a new kind of thing is one more Source in
Kompan.state_sources(), nothing else. A source missing from the snapshot (the
first run, a newly added source) starts from what is there now: no false changes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, NamedTuple

SHOWN = 8  # changes told at most; the rest only counted


class Source(NamedTuple):
    key: str  # its name in the snapshot
    items: Callable[[], dict[str, str]]  # {id: what the AI is told about it}
    added: str  # "{}" - the text of an item that appeared
    removed: str = ""  # an item that is gone; "" - not told


def _write_json(path: Path, data: dict) -> None:
    partial = path.with_name(path.name + ".part")
    partial.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    partial.replace(path)


class State:
    def __init__(self, data: Path, sources: list[Source]):
        self.path = data / "stan_migawka.json"
        self.sources = sources

    def current(self) -> dict[str, dict[str, str]]:
        return {source.key: source.items() for source in self.sources}

    def _saved(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError:
            return {}
        return saved if isinstance(saved, dict) else {}

    def changes(self) -> tuple[list[str], dict]:
        """(what changed since the snapshot, the state now - the next snapshot)."""
        current = self.current()
        saved = self._saved()
        found = []
        for source in self.sources:
            before = saved.get(source.key)
            if not isinstance(before, dict):
                continue
            now = current[source.key]
            found += [source.added.format(text) for key, text in now.items() if key not in before]
            if source.removed:
                found += [source.removed.format(text) for key, text in before.items() if key not in now]
        return found, current

    def save(self, snapshot: dict) -> None:
        _write_json(self.path, snapshot)

    def known(self, key: str, items: dict[str, str]) -> None:
        """Items the AI took part in (e.g. a message sent from a conversation):
        into the snapshot, so the next conversation does not tell them as a
        change. Without a snapshot of that source nothing to do (it starts
        from what is there then)."""
        saved = self._saved()
        if isinstance(saved.get(key), dict):
            saved[key].update(items)
            self.save(saved)


def changes_text(changes: list[str]) -> str:
    """For the opening of a conversation; "" - nothing changed."""
    if not changes:
        return ""
    lines = [f"- {change}" for change in changes[:SHOWN]]
    if len(changes) > SHOWN:
        lines.append(f"- i jeszcze {len(changes) - SHOWN} innych zmian.")
    return "\n(Od ostatniej rozmowy zmieniło się, to pewne:\n" + "\n".join(lines) + ")"
