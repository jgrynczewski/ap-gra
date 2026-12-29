"""The fragments of the user's own story (docs/kompan.md -> Biograf): one file per
fragment in dane-kompan/biografia/<id>.json, every sentence with the question
and the answer it comes from. Nothing here is sent or published. A removed
fragment goes to biografia/usuniete/, older texts stay in "wersje"."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from kreator.wspolne import new_id

FRAGMENT_ID = re.compile(r"[0-9a-z-]+")


def fragment_text(fragment: dict) -> str:
    return " ".join(s["tekst"] for s in fragment["zdania"])


class Biography:
    def __init__(self, data: Path):
        self.directory = data / "biografia"
        self._lock = threading.Lock()

    def _path(self, fid: str) -> Path | None:
        return self.directory / f"{fid}.json" if FRAGMENT_ID.fullmatch(fid) else None

    def get(self, fid: str) -> dict | None:
        path = self._path(fid)
        return json.loads(path.read_text(encoding="utf-8")) if path and path.is_file() else None

    def all(self) -> list[dict]:
        """In the order they were told."""
        if not self.directory.is_dir():
            return []
        found = [json.loads(p.read_text(encoding="utf-8")) for p in self.directory.glob("*.json")]
        return sorted(found, key=lambda f: (f["utworzono"], f["id"]))

    def chapters(self) -> dict[str, list[dict]]:
        """The fragments by chapter, chapters in the order of their first fragment."""
        found: dict[str, list[dict]] = {}
        for fragment in self.all():
            found.setdefault(fragment["rozdzial"], []).append(fragment)
        return found

    def save(self, chapter: str, title: str, sentences: list[dict], session: str, fixing: str = "") -> dict:
        """sentences: [{"tekst", "pytanie", "odpowiedz"}]; fixing - the id of the
        fragment this is a new version of."""
        with self._lock:
            now = datetime.now(timezone.utc).isoformat()
            fragment = self.get(fixing) if fixing else None
            if fragment is None:
                fragment = {"id": new_id(), "utworzono": now, "wersje": []}
            else:
                fragment["wersje"].append({"tytul": fragment["tytul"], "zdania": fragment["zdania"],
                                           "data": fragment["zmieniono"]})
            fragment.update(rozdzial=chapter, tytul=title, zdania=sentences, zmieniono=now, rozmowa=session)
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self._path(fragment["id"])
            partial = path.with_name(path.name + ".part")
            partial.write_text(json.dumps(fragment, ensure_ascii=False, indent=2), encoding="utf-8")
            partial.replace(path)
            return fragment

    def remove(self, fid: str) -> bool:
        with self._lock:
            path = self._path(fid)
            if path is None or not path.is_file():
                return False
            removed = self.directory / "usuniete"
            removed.mkdir(exist_ok=True)
            os.replace(path, removed / path.name)
            return True
