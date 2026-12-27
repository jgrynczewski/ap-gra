"""What the creator shares with Kompan: ids, recordings of texts, the fixed
texts of the games board in AP.

The conversation about a new game moved to Kompan (kompan/skills/games.py,
ablelab-plany #170); the creator only makes games (kreator/tworzenie.py).
"""

from __future__ import annotations

from datetime import datetime
from secrets import token_hex

from engine import voice

TITLE_CHARS = 40  # the title of a game: the tile on the games board in AP

# Fixed texts of the GRY PRZYGODOWE board in AP (modules/przygody.py), read in the narrator's voice
INTERFACE = {
    "stworz_gre": "Stwórz grę",  # the tile that opens Kompan's skill Gry
    "w_trakcie": "Ta gra jeszcze się tworzy.",
    "nieudana": "Nie udało się stworzyć tej gry.",
}


def audio_of(narrator, text: str, url_prefix: str) -> dict | None:
    """{"url", "duration"} of a recording already made, or None (never
    records - that is done before a text is shown)."""
    if not (narrator and text):
        return None
    path = narrator.cache / f"{voice.key(text)}.wav"
    if not path.exists():
        return None
    return {"url": f"{url_prefix.rstrip('/')}/{path.name}", "duration": round(voice.duration(path), 2)}


def new_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + token_hex(2)
