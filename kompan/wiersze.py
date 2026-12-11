"""Poems written with Kompan (docs/kompan.md -> Wiersze).

A finished poem is saved like a finished game: one file per poem in
dane-kompan/wiersze/<id>.json, so the user can go back to it later (the
"Wiersze" board in AP). Saving the same title again in the same conversation
(after "Popraw"), or in a conversation started to fix this poem, makes a new
version; the older texts stay in "wersje". A removed poem goes to
wiersze/usuniete/ - nothing is lost, it can be brought back by hand.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from kreator.rozmowa import new_id

POEM_ID = re.compile(r"[0-9a-z-]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()  # microseconds: the order of poems saved in one second


def _same(a: str, b: str) -> bool:
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


class Poems:
    def __init__(self, data: Path):
        self.directory = data / "wiersze"
        self._lock = threading.Lock()

    def _path(self, pid: str) -> Path | None:
        return self.directory / f"{pid}.json" if POEM_ID.fullmatch(pid) else None

    def get(self, pid: str) -> dict | None:
        path = self._path(pid)
        if path is None or not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def all(self) -> list[dict]:
        """Newest first (by when the poem was first saved)."""
        if not self.directory.is_dir():
            return []
        poems = [json.loads(p.read_text(encoding="utf-8")) for p in self.directory.glob("*.json")]
        return sorted(poems, key=lambda p: (p["utworzono"], p["id"]), reverse=True)

    def remove(self, pid: str) -> bool:
        """Moves the poem to wiersze/usuniete/; False - no such poem."""
        with self._lock:
            path = self._path(pid)
            if path is None or not path.is_file():
                return False
            removed = self.directory / "usuniete"
            removed.mkdir(exist_ok=True)
            os.replace(path, removed / path.name)
            return True

    def save(self, title: str, text: str, conversation: str, fixing: str = "") -> tuple[dict, bool]:
        """(the poem, True if it is a new version of one saved before).
        fixing - the id of the poem the conversation was started to fix."""
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            now = _now()
            same = [p for p in self.all() if (p.get("rozmowa") == conversation or (fixing and p["id"] == fixing))
                    and _same(p["tytul"], title)]
            if same:
                poem = same[0]
                if poem["tekst"] == text:
                    return poem, True
                poem["wersje"].append({"tekst": poem["tekst"], "data": poem["zmieniono"]})
                poem.update(tytul=title, tekst=text, zmieniono=now)
                again = True
            else:
                poem = {"id": new_id(), "tytul": title, "tekst": text, "utworzono": now, "zmieniono": now,
                        "wersje": [], "rozmowa": conversation, "opublikowany": False}
                again = False
            path = self._path(poem["id"])
            partial = path.with_name(path.name + ".part")
            partial.write_text(json.dumps(poem, ensure_ascii=False, indent=2), encoding="utf-8")
            partial.replace(path)
            return poem, again
