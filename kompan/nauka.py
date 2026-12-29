"""What the user has learnt with Nauczyciel (docs/kompan.md -> Nauczyciel):
dane-kompan/nauka/postepy.json. The program, not the AI, decides what to
review and when: each concept waits longer after every good answer
(INTERVALS) and comes back the next day after a wrong one."""

from __future__ import annotations

import copy
import json
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

INTERVALS = (1, 3, 7, 16, 35)  # days to the next review after 1, 2, 3... good answers in a row


def _today() -> date:
    return datetime.now(ZoneInfo("Europe/Warsaw")).date()


def _key(text: str) -> str:
    return " ".join(text.split()).lower()


class Progress:
    def __init__(self, data: Path, today: Callable[[], date] = _today):
        self.path = data / "nauka" / "postepy.json"
        self.today = today
        self._lock = threading.Lock()

    def load(self) -> dict:
        """{"pojecia": [{"temat", "pojecie", "pudelko", "nastepna", "dobrze", "zle"}],
        "lekcje": [{"temat", "streszczenie", "data"}]}"""
        if not self.path.is_file():
            return {"pojecia": [], "lekcje": []}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, saved: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_name(self.path.name + ".part")
        partial.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding="utf-8")
        partial.replace(self.path)

    @staticmethod
    def _find(saved: dict, topic: str, concept: str) -> int | None:
        for i, item in enumerate(saved["pojecia"]):
            if (_key(item["temat"]), _key(item["pojecie"])) == (_key(topic), _key(concept)):
                return i
        return None

    def answered(self, topic: str, concept: str, good: bool) -> dict | None:
        """One checking question answered; returns the concept as it was before
        (None - a new one), for undo()."""
        with self._lock:
            saved, today = self.load(), self.today()
            i = self._find(saved, topic, concept)
            if i is None:
                before = None
                item = {"temat": topic, "pojecie": concept, "pudelko": 0, "nastepna": today.isoformat(),
                        "dobrze": 0, "zle": 0}
                saved["pojecia"].append(item)
            else:
                item = saved["pojecia"][i]
                before = copy.deepcopy(item)
            if not good:
                item.update(pudelko=0, zle=item["zle"] + 1, nastepna=(today + timedelta(days=1)).isoformat())
            else:
                item["dobrze"] += 1
                if item["nastepna"] <= today.isoformat():  # asked again too early: the review stays where it was
                    item["pudelko"] = min(item["pudelko"] + 1, len(INTERVALS))
                    item["nastepna"] = (today + timedelta(days=INTERVALS[item["pudelko"] - 1])).isoformat()
            self._write(saved)
            return before

    def undo(self, topic: str, concept: str, before: dict | None) -> None:
        """WRÓĆ after a checking question (a wrong button): as if not answered."""
        with self._lock:
            saved = self.load()
            i = self._find(saved, topic, concept)
            if i is None:
                return
            if before is None:
                del saved["pojecia"][i]
            else:
                saved["pojecia"][i] = before
            self._write(saved)

    def due(self) -> list[dict]:
        """To review today, the longest waiting first."""
        today = self.today().isoformat()
        return sorted((item for item in self.load()["pojecia"] if item["nastepna"] <= today),
                      key=lambda item: item["nastepna"])

    def add_lesson(self, topic: str, summary: str) -> None:
        with self._lock:
            saved = self.load()
            saved["lekcje"].append({"temat": topic, "streszczenie": summary, "data": self.today().isoformat()})
            self._write(saved)
