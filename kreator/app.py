"""HTTP API of the game creator (docs/kreator-gier.md, docs/api.md).

    uvicorn kreator.app:app --port 8767

The ap-gra-kreator service: the only one with internet and the API key.
Every request returns at once (well within the 10 s of AP's gra_client).

The idea of a game comes from Kompan (the skill Gry, kompan/skills/games.py,
ablelab-plany #170; the old conversation here, /v1/kreator/rozmowy, is gone):
POST /v1/kreator/zadania hands it to the workshop (kreator/tworzenie.py), the
game is made in the background in dane/zadania/<id>/ (the id of the Kompan
session) and appears in dane/gry/ when ready. Unfinished games go on when the
service starts. The limit of games (kreator/limity.py) is kept here.
"""

from __future__ import annotations

import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .ai import AI, EFFORT, GAME_EFFORT, MODEL, configured
from .limity import blocked
from .wspolne import INTERFACE, TITLE_CHARS, audio_of
from .rysowanie import Painter
from .tworzenie import Workshop
from engine import logs
from tools import liczniki

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("AP_GRA_DATA", ROOT / "dane"))
RECORDINGS = DATA / "nagrania"  # cache of the narrator's recordings of the board's texts
MODELS = Path(os.environ.get("AP_GRA_MODELS", ROOT / "models"))
AUDIO_URL = "/v1/kreator/audio"
RECORDING = re.compile(r"[0-9a-f]+\.wav")
GAME_TASK = re.compile(r"[0-9a-z-]+")  # id of a Kompan session (wspolne.new_id) - no paths


def _narrator():
    """Piper in the image (stage 2); without it - no recordings, AP reads
    with its own voice."""
    try:
        import piper  # noqa: F401

        from tools.nagraj import Narrator, model_path
    except ImportError:
        return None
    return Narrator(MODELS, RECORDINGS) if model_path(MODELS).exists() else None


def record_interface(narrator) -> None:
    """Recordings of the fixed texts (buttons, messages) right after the
    start - AP reads them in the narrator's voice from the first visit."""
    for text in INTERFACE.values():
        try:
            narrator.recording(text)
        except Exception as error:  # noqa: BLE001 - AP reads with its own voice then
            log.warning("recording failed chars=%s kind=%s", len(text), type(error).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.workshop.resume()
    if app.state.narrator is not None:
        threading.Thread(target=record_interface, args=(app.state.narrator,), daemon=True).start()
    # Daily sums of tokens and USD (tools/liczniki.py, ablelab-plany #49)
    threading.Thread(target=liczniki.forever, args=(DATA, "user.creator"), daemon=True).start()
    yield


log = logs.setup("kreator", model=MODEL, effort=EFFORT, game_effort=GAME_EFFORT, ai=configured())
app = FastAPI(title="ap-gra-kreator", lifespan=lifespan)
logs.log_requests(app, "kreator")
app.state.ai = AI()
app.state.narrator = _narrator()
# The drawing service (ap-gra-rysownik, no network) sees only dane/rysownik/
app.state.workshop = Workshop(DATA, app.state.ai, app.state.narrator, painter=Painter(DATA / "rysownik"))


class NotFound(Exception):
    pass


@app.exception_handler(NotFound)
def not_found(request: Request, error: NotFound) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=404)


@app.get("/v1/kreator/health")
def health() -> dict:
    narrator = app.state.narrator
    return {"ok": True, "ai": configured(), "nagrania": narrator is not None,
            # Texts of the games board, read in the narrator's voice (recorded at the start)
            "interface": {name: {"text": text, "audio": audio_of(narrator, text, AUDIO_URL)}
                          for name, text in INTERFACE.items()}}


class Idea(BaseModel):
    """An approved idea from Kompan's skill Gry (kompan/skills/games.py):
    the same as conversation.idea() after ROZPOCZNIJ, with the id of the
    Kompan session (one session = one game)."""
    id: str = Field(pattern=f"^{GAME_TASK.pattern}$", max_length=40)
    tytul: str = Field(min_length=1, max_length=TITLE_CHARS)
    streszczenie: str = Field(min_length=1, max_length=2000)
    rozmowa: list[dict] = []


@app.get("/v1/kreator/limit")
def limit() -> dict:
    """May a game be made now (kreator/limity.py)? Kompan asks before it
    offers or starts the skill Gry; the text says when the next game can be made."""
    used_up = blocked(app.state.workshop.views())
    return {"wolno": not used_up, "tekst": used_up}


_ordering = threading.Lock()  # the check of the limit and adding the game: one order at a time


@app.post("/v1/kreator/zadania")
def order(body: Idea) -> JSONResponse:
    """ROZPOCZNIJ in Kompan: the game goes to the workshop. The same id again
    returns the game already being made (Kompan may repeat after an error);
    a used-up limit - 409 with the text for the user, nothing is made."""
    with _ordering:
        task = app.state.workshop.get(body.id)
        if task is None:
            used_up = blocked(app.state.workshop.views())
            if used_up:
                return JSONResponse({"error": used_up, "limit": True}, status_code=409)
            idea = {"tytul": body.tytul.strip(), "streszczenie": body.streszczenie.strip(),
                    "rozmowa": body.rozmowa}
            task = app.state.workshop.add(body.id, idea)
    return JSONResponse(task.view())


@app.get("/v1/kreator/gry")
def games_being_made() -> dict:
    """Games made by the creator: in progress, ready and failed."""
    return {"gry": app.state.workshop.views()}


@app.get("/v1/kreator/gry/{cid}")
def game_being_made(cid: str) -> dict:
    task = app.state.workshop.get(cid) if GAME_TASK.fullmatch(cid) else None
    if task is None:
        raise NotFound(f"Nie ma tworzonej gry {cid!r}.")
    return task.view()


@app.get("/v1/kreator/audio/{name}")
def audio(name: str) -> FileResponse:
    narrator = app.state.narrator
    path = narrator.cache / name if narrator else None
    if not (RECORDING.fullmatch(name) and path and path.is_file()):
        raise NotFound(f"Nie ma nagrania {name!r}.")
    return FileResponse(path, media_type="audio/wav")
