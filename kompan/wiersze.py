"""Poems written with Kompan (docs/kompan.md -> Wiersze).

A finished poem is saved like a finished game: one file per poem in
dane-kompan/wiersze/<id>.json, so the user can go back to it later (the
"Wiersze" board in AP). Saving the same title again in the same conversation
(after "Popraw"), or in a conversation started to fix this poem, makes a new
version; the older texts stay in "wersje". A removed poem goes to
wiersze/usuniete/ - nothing is lost, it can be brought back by hand.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from kreator.rozmowa import new_id

logger = logging.getLogger("kompan.wiersze")

POEM_ID = re.compile(r"[0-9a-z-]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()  # microseconds: the order of poems saved in one second


def stanzas(text: str) -> str:
    """The text for AbleLab Studio: lines without trailing spaces, exactly one
    empty line between stanzas, nothing around."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")


def studio_title(title: str) -> str:
    """The title as Wicero keeps it: white space joined (wicero#12)."""
    return " ".join(title.split())


def spoken_poem(title: str, text: str) -> str:
    """What the narrator reads: the title, then the poem."""
    title = studio_title(title)
    return f"{title}{'' if title[-1:] in '.!?…' else '.'}\n\n{text}" if title else text


def _audio(narrator, spoken: str) -> str | None:
    """The narrator's mp3 in base64; None when recording or encoding fails -
    the poem goes out without the recording then (Wicero takes it so)."""
    try:
        from tools.web import mp3  # lameenc only when there is a narrator

        wav = narrator.recording(spoken)
        path = wav.with_suffix(".mp3")
        if not path.exists():  # the same text - the same recording (cache by the text)
            fd, name = tempfile.mkstemp(suffix=".mp3.part", dir=path.parent)  # two requests at once
            os.close(fd)
            partial = Path(name)
            try:
                mp3(wav, partial)
                partial.replace(path)
            finally:
                partial.unlink(missing_ok=True)
        return base64.b64encode(path.read_bytes()).decode("ascii")
    except Exception as error:  # noqa: BLE001
        logger.warning("poem recording failed kind=%s", type(error).__name__)
        return None


def studio_export(poem: dict, narrator=None) -> dict:
    """A poem ready to publish in AbleLab Studio (ablelab-plany #61, #114) - the
    body AP sends to Wicero as it is: {"source", "title", "text", "audio"}
    ("audio" - the narrator reading it, mp3 in base64; None without Piper or
    when the recording fails). Nothing goes out from here."""
    text = stanzas(poem["tekst"])
    title = studio_title(poem["tytul"])
    audio = _audio(narrator, spoken_poem(title, text)) if narrator is not None else None
    return {"source": poem["id"], "title": title, "text": text, "audio": audio}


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

    def known(self, conversation: str, title: str, text: str) -> bool:
        """Already there (also among the removed ones - a poem removed by the
        user does not come back): the same title in the same conversation, or
        the same text anywhere."""
        removed = self.directory / "usuniete"
        paths = list(self.directory.glob("*.json")) + list(removed.glob("*.json")) if self.directory.is_dir() else []
        for path in paths:
            poem = json.loads(path.read_text(encoding="utf-8"))
            if (poem.get("rozmowa") == conversation and _same(poem["tytul"], title)) or _same(poem["tekst"], text):
                return True
        return False

    def add_old(self, title: str, versions: list[str], date: str, conversation: str) -> dict | None:
        """An old poem found in a conversation log (tools/import_wierszy.py):
        the last version is the poem, the earlier ones go to "wersje"; date -
        the date of the conversation. None - already there (known())."""
        with self._lock:
            if not versions or self.known(conversation, title, versions[-1]):
                return None
            self.directory.mkdir(parents=True, exist_ok=True)
            pid = new_id()
            while (self.directory / f"{pid}.json").exists():
                pid = new_id()
            poem = {"id": pid, "tytul": title, "tekst": versions[-1], "utworzono": date, "zmieniono": date,
                    "wersje": [{"tekst": text, "data": date} for text in versions[:-1]],
                    "rozmowa": conversation, "opublikowany": False, "import": True}
            path = self._path(pid)
            partial = path.with_name(path.name + ".part")
            partial.write_text(json.dumps(poem, ensure_ascii=False, indent=2), encoding="utf-8")
            partial.replace(path)
            return poem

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
