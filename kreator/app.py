"""HTTP API of the game creator (docs/kreator-gier.md, docs/api.md).

    uvicorn kreator.app:app --port 8767

The ap-gra-kreator service: the only one with internet and the API key.
Every request returns at once (well within the 10 s of AP's gra_client); the
AI works in the background and AP asks for the conversation state.

Conversations live in dane/rozmowy/<id>/ (log.jsonl - the full history,
stan.json - the current state). The conversations of this run are kept in
memory; after a restart AP starts a new conversation (the old logs stay).

ROZPOCZNIJ hands the idea to the workshop (kreator/tworzenie.py): the game
is made in the background in dane/zadania/<id>/ (the same id) and appears
in dane/gry/ when ready. Unfinished games go on when the service starts.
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
from .rozmowa import (INTERFACE, TITLE_CHARS, ZATWIERDZONA, Conversation, ConversationError, audio_of,
                      new_id)
from .rysowanie import Painter
from .tworzenie import Workshop
from engine import logs
from tools import liczniki

LIMIT = "limit"  # POST /rozmowy: no conversation, the text says when the next game can be made

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("AP_GRA_DATA", ROOT / "dane"))
CONVERSATIONS = DATA / "rozmowy"
RECORDINGS = DATA / "nagrania"  # cache of the narrator's recordings of questions
MODELS = Path(os.environ.get("AP_GRA_MODELS", ROOT / "models"))
AUDIO_URL = "/v1/kreator/audio"
RECORDING = re.compile(r"[0-9a-f]+\.wav")
GAME_TASK = re.compile(r"[0-9a-z-]+")  # id of a conversation (rozmowa.new_id) - no paths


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
app.state.run = None  # tests: run the AI work synchronously
# The drawing service (ap-gra-rysownik, no network) sees only dane/rysownik/
app.state.workshop = Workshop(DATA, app.state.ai, app.state.narrator, painter=Painter(DATA / "rysownik"))
conversations: dict[str, Conversation] = {}


class NotFound(Exception):
    pass


@app.exception_handler(ConversationError)
def conversation_error(request: Request, error: ConversationError) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=409)


@app.exception_handler(NotFound)
def not_found(request: Request, error: NotFound) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=404)


def _conversation(cid: str) -> Conversation:
    found = conversations.get(cid)
    if found is None:
        raise NotFound(f"Nie ma rozmowy {cid!r}.")
    return found


class Answer(BaseModel):
    opcja: int  # number of the option, from 1


@app.get("/v1/kreator/health")
def health() -> dict:
    narrator = app.state.narrator
    return {"ok": True, "ai": configured(), "nagrania": narrator is not None,
            # Buttons of the conversation board, read in the narrator's voice
            # (recorded with the first question)
            "interface": {name: {"text": text, "audio": audio_of(narrator, text, AUDIO_URL)}
                          for name, text in INTERFACE.items()}}


def limit_view(text: str) -> dict:
    """No conversation: the limit of games is used up (kreator/limity.py).
    AP reads the text and goes back to the games."""
    narrator = app.state.narrator
    if narrator is not None:
        try:
            narrator.recording(text)  # a second or two, then from the cache
        except Exception as error:  # noqa: BLE001 - AP reads with its own voice then
            log.warning("recording failed chars=%s kind=%s", len(text), type(error).__name__)
    return {"id": "", "status": LIMIT, "tekst": text, "audio": audio_of(narrator, text, AUDIO_URL),
            "opcje": [], "mozna_wrocic": False, "pytanie_nr": 0, "tytul": ""}


@app.post("/v1/kreator/rozmowy")
def start() -> dict:
    used_up = blocked(app.state.workshop.views())
    if used_up:
        return limit_view(used_up)
    kwargs = {"run": app.state.run} if app.state.run else {}
    conversation = Conversation(CONVERSATIONS / new_id(), app.state.ai, app.state.narrator,
                                AUDIO_URL, **kwargs)
    conversations[conversation.id] = conversation
    conversation.start()
    return conversation.view()


@app.get("/v1/kreator/rozmowy/{cid}")
def state(cid: str) -> dict:
    return _conversation(cid).view()


@app.post("/v1/kreator/rozmowy/{cid}/odpowiedz")
def answer(cid: str, body: Answer) -> dict:
    conversation = _conversation(cid)
    conversation.answer(body.opcja)
    if conversation.status == ZATWIERDZONA:
        app.state.workshop.add(conversation.id, conversation.idea())
    return conversation.view()


@app.post("/v1/kreator/rozmowy/{cid}/wroc")
def back(cid: str) -> dict:
    conversation = _conversation(cid)
    conversation.back()
    return conversation.view()


@app.post("/v1/kreator/rozmowy/{cid}/przerwij")
def stop(cid: str) -> dict:
    conversation = _conversation(cid)
    conversation.stop()
    return conversation.view()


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


@app.post("/v1/kreator/zadania")
def order(body: Idea) -> JSONResponse:
    """ROZPOCZNIJ in Kompan: the game goes to the workshop. The same id again
    returns the game already being made (Kompan may repeat after an error);
    a used-up limit - 409 with the text for the user, nothing is made."""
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
