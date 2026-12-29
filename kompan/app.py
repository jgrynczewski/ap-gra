"""HTTP API of Kompan (docs/kompan.md, docs/api.md).

    uvicorn kompan.app:app --port 8768

The ap-gra-kompan service: its own key (.env.kompan) and its own data
(dane-kompan/), which no other service sees. Every request returns at once;
the AI works in the background and AP asks for the state of the conversation.
"""

from __future__ import annotations

import os
import re
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from kreator.ai import AI, configured
from kreator.wspolne import audio_of
from engine import logs
from tools import liczniki

from .notatki import GUESS
from .rozmowa import INTERFACE, RETURN_LABEL, ConversationError, Conversation, Kompan
from .poczta import Inbox, writer
from .wiersze import studio_export
from .skrzynka import MAIL_BUTTON, POCZTA, ROZMOWA, entry_news, postponed_news
from .wiadomosci import Gmail
from .koszty import CONVERSATION, Costs
from .skills import SkillSettings, load_settings
from .skills.letters import INTERFACE as LETTERS_INTERFACE, LETTERS
from .skills.poems import DEFAULT_LIMIT_USD as POEMS_LIMIT_USD, DEFAULT_MODEL as POEMS_MODEL
from .skills.poems import INTERFACE as POEMS_INTERFACE, POEMS
from .skills import games
from .skills.biographer import BIOGRAPHER, DEFAULT_LIMIT_USD as BIOGRAPHER_LIMIT_USD, INTERFACE as BIOGRAPHER_INTERFACE
from .skills.poems import EARLIER_INTERFACE
from .skills.teacher import DEFAULT_LIMIT_USD as TEACHER_LIMIT_USD, INTERFACE as TEACHER_INTERFACE, TEACHER
from .biografia import fragment_text

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("AP_KOMPAN_DATA", ROOT / "dane-kompan"))
MODELS = Path(os.environ.get("AP_GRA_MODELS", ROOT / "models"))
# The shared daily limit; each skill: AP_KOMPAN_<SKILL>_MODEL/_WYSILEK/_LIMIT_USD
# (docs/kompan.md -> Umiejętności). The conversation defaults to the old names.
LIMIT_USD = float(os.environ.get("AP_KOMPAN_LIMIT_USD", "5"))
CONVERSATION_SETTINGS = load_settings(CONVERSATION, SkillSettings(
    model=os.environ.get("AP_KOMPAN_MODEL", "claude-opus-5-5"), effort=os.environ.get("AP_KOMPAN_EFFORT", "medium")))
MODEL = CONVERSATION_SETTINGS.model
EFFORT = CONVERSATION_SETTINGS.effort
LETTERS_SETTINGS = load_settings(LETTERS, SkillSettings(model=MODEL, effort=EFFORT))
INTERFACE.update(LETTERS_INTERFACE)
# Wiersze: Opus and 2 USD a day by default (owner 2026-12-27), inside the limit of all
POEMS_SETTINGS = load_settings(POEMS, SkillSettings(model=POEMS_MODEL, effort=EFFORT, limit_usd=POEMS_LIMIT_USD))
INTERFACE.update(POEMS_INTERFACE)
# Gry (#170): like Wiersze; the game is made by the creator on the compose network.
# The test instance has no creator unless set (a test must not make games on the real board)
GAMES_SETTINGS = load_settings(games.GAMES, SkillSettings(model=games.DEFAULT_MODEL, effort=EFFORT,
                                                          limit_usd=games.DEFAULT_LIMIT_USD))
KREATOR_URL = os.environ.get("AP_KOMPAN_KREATOR_URL",
                             "" if os.environ.get("AP_KOMPAN_TEST") else games.DEFAULT_KREATOR_URL)
INTERFACE.update(games.INTERFACE)
# Off unless set to 1 (docs/kompan.md -> Biograf, Nauczyciel, Poeta czyta wiersze): the
# conversation's model and 1 USD a day by default, inside the limit of all


def _optional_settings(skill: str, limit_usd: float) -> SkillSettings | None:
    if os.environ.get(f"AP_KOMPAN_{skill.upper()}", "").strip() != "1":
        return None
    return load_settings(skill, SkillSettings(model=MODEL, effort=EFFORT, limit_usd=limit_usd))


BIOGRAPHER_SETTINGS = _optional_settings(BIOGRAPHER, BIOGRAPHER_LIMIT_USD)
TEACHER_SETTINGS = _optional_settings(TEACHER, TEACHER_LIMIT_USD)
READ_EARLIER_POEMS = os.environ.get("AP_KOMPAN_WIERSZE_DAWNE", "").strip() == "1"
INTERFACE.update({**(BIOGRAPHER_INTERFACE if BIOGRAPHER_SETTINGS else {}),
                  **(TEACHER_INTERFACE if TEACHER_SETTINGS else {}),
                  **(EARLIER_INTERFACE if READ_EARLIER_POEMS else {})})
# Looking something up on the internet: searches a day (0 - off) and the model
# of the search (the same as the conversation unless set)
SEARCH_LIMIT = int(os.environ.get("AP_KOMPAN_SZUKANIE_LIMIT", "10"))
SEARCH_MODEL = os.environ.get("AP_KOMPAN_SZUKANIE_MODEL", MODEL)
# Kompan's own Gmail account and its app password (only in .env.kompan)
GMAIL = Gmail(os.environ.get("AP_KOMPAN_GMAIL", ""), os.environ.get("AP_KOMPAN_GMAIL_HASLO", ""))
# The same account, read by IMAP (stage 5) - only what came after it was connected
INBOX = Inbox(GMAIL.user, GMAIL.password, DATA / "poczta_stan.json")
# The test instance (service ap-gra-kompan-test, docs/kompan.md -> Testy bez
# psucia danych): own data, key and costs; AP says it on the entry screen
TEST = os.environ.get("AP_KOMPAN_TEST", "") == "1"
if TEST:
    INTERFACE["kompan"] = "Kompan, wersja testowa"
AUDIO_URL = "/v1/kompan/audio"
RECORDING = re.compile(r"[0-9a-f]+\.wav")
CONVERSATION_ID = re.compile(r"[0-9a-z-]+")
NOTE_ID = re.compile(r"[0-9a-f]+")


def _narrator():
    """Piper in the image; without it - no recordings, AP reads with its own voice."""
    try:
        import piper  # noqa: F401

        from tools.nagraj import Narrator, model_path
    except ImportError:
        return None
    return Narrator(MODELS, DATA / "nagrania") if model_path(MODELS).exists() else None


def record_interface(narrator) -> None:
    for text in INTERFACE.values():
        try:
            narrator.recording(text)
        except Exception as error:  # noqa: BLE001 - AP reads with its own voice then
            log.warning("interface recording failed chars=%s kind=%s", len(text), type(error).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    narrator = app.state.kompan.narrator
    if narrator is not None:
        def record_all() -> None:
            record_interface(narrator)
            try:  # recordings from mails that waited for Piper (zalaczniki.py)
                app.state.kompan.retry_recordings()
            except Exception as error:  # noqa: BLE001
                log.warning("mail recordings retry failed kind=%s", type(error).__name__)

        threading.Thread(target=record_all, daemon=True).start()
    # Messages that failed (no internet) are sent again every few minutes
    threading.Thread(target=app.state.kompan.outbox.retry_forever, daemon=True).start()
    # New mails: the mailbox every minute
    if app.state.kompan.checker:
        threading.Thread(target=app.state.kompan.checker.forever, daemon=True).start()
    # Daily sums of tokens and USD (tools/liczniki.py, ablelab-plany #49)
    # The conversation, Listy and Wiersze apart (#169)
    threading.Thread(target=liczniki.forever, args=(DATA, liczniki.KOMPAN), daemon=True).start()
    yield


log = logs.setup("kompan", model=MODEL, effort=EFFORT, limit_usd=LIMIT_USD,
                 conversation_limit_usd=CONVERSATION_SETTINGS.limit_usd, search_limit=SEARCH_LIMIT,
                 letters_model=LETTERS_SETTINGS.model, letters_limit_usd=LETTERS_SETTINGS.limit_usd,
                 poems_model=POEMS_SETTINGS.model, poems_limit_usd=POEMS_SETTINGS.limit_usd,
                 games_model=GAMES_SETTINGS.model, games_limit_usd=GAMES_SETTINGS.limit_usd,
                 kreator=bool(KREATOR_URL),
                 ai=configured(), mail=GMAIL.configured(), test=TEST)
app = FastAPI(title="ap-gra-kompan", lifespan=lifespan)
logs.log_requests(app, "kompan")
COSTS = Costs(DATA / "koszty.jsonl", LIMIT_USD, skill_limits={
    skill: settings.limit_usd for skill, settings in ((CONVERSATION, CONVERSATION_SETTINGS),
                                                      (LETTERS, LETTERS_SETTINGS), (POEMS, POEMS_SETTINGS),
                                                      (games.GAMES, GAMES_SETTINGS),
                                                      (BIOGRAPHER, BIOGRAPHER_SETTINGS), (TEACHER, TEACHER_SETTINGS))
    if settings is not None and settings.limit_usd is not None})
app.state.kompan = Kompan(DATA, AI(model=MODEL, effort=EFFORT), _narrator(), AUDIO_URL, LIMIT_USD, costs=COSTS,
                          conversation_settings=CONVERSATION_SETTINGS, letters_settings=LETTERS_SETTINGS,
                          letters_ai=AI(model=LETTERS_SETTINGS.model, effort=LETTERS_SETTINGS.effort),
                          poems_settings=POEMS_SETTINGS,
                          poems_ai=AI(model=POEMS_SETTINGS.model, effort=POEMS_SETTINGS.effort),
                          games_settings=GAMES_SETTINGS,
                          games_ai=AI(model=GAMES_SETTINGS.model, effort=GAMES_SETTINGS.effort),
                          kreator_url=KREATOR_URL, read_earlier_poems=READ_EARLIER_POEMS,
                          biographer_settings=BIOGRAPHER_SETTINGS, teacher_settings=TEACHER_SETTINGS,
                          send=GMAIL if GMAIL.configured() else None,
                          fetch=INBOX if GMAIL.configured() else None,
                          search_limit=SEARCH_LIMIT, search_ai=AI(model=SEARCH_MODEL, effort=EFFORT))


class NotFound(Exception):
    pass


@app.exception_handler(ConversationError)
def conversation_error(request: Request, error: ConversationError) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=409)


@app.exception_handler(ValueError)
def mailbox_error(request: Request, error: ValueError) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=409)


@app.exception_handler(NotFound)
def not_found(request: Request, error: NotFound) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=404)


def _conversation(cid: str) -> Conversation:
    """A conversation or a letter (the skill Listy) - the same requests. A
    conversation gone on in a letter: the letter, until it comes back."""
    kompan = app.state.kompan
    found = kompan.session(cid) if CONVERSATION_ID.fullmatch(cid) else None
    if found is None:
        raise NotFound(f"Nie ma rozmowy {cid!r}.")
    return found.active()


def _view(conversation: Conversation) -> dict:
    """After a choice the conversation may have gone on in a letter, and a letter
    may have come back to its conversation: AP gets what is shown now."""
    return conversation.active().view()


class Answer(BaseModel):
    opcja: int  # number of the option, from 1


@app.get("/v1/kompan/health")
def health() -> dict:
    kompan = app.state.kompan
    narrator = kompan.narrator
    latest = kompan.latest()
    label = RETURN_LABEL + latest.title() if latest else ""
    return {"ok": True, "ai": configured(), "nagrania": narrator is not None, "test": TEST,
            "umiejetnosci": [skill.name for skill in kompan.skills.all()],
            "interface": {name: {"text": text, "audio": audio_of(narrator, text, AUDIO_URL)}
                          for name, text in INTERFACE.items()},
            # What WRÓĆ DO ROZMOWY goes back to; null - the first visit
            "ostatnia": {"id": latest.id, "tytul": latest.title(), "etykieta": label,
                         "audio": audio_of(narrator, label, AUDIO_URL)} if latest else None,
            "notatki": len(kompan.notes.entries()),
            # Messages (stage 4): mail account set, people from osoby.json, waiting to be sent
            "poczta": kompan.messages_on, "osoby": kompan.people.names(),
            "osoby_blad": kompan.people.problem(),
            "wiadomosci_czekaja": len(kompan.outbox.waiting()),
            # Incoming (stage 5): who wrote new ones (the announcement at the entry), how
            # many wait for an answer (WIADOMOŚCI (n)), whether there is any correspondence
            "poczta_nowe": list(dict.fromkeys(writer(m) for m in kompan.correspondence.new())),
            "poczta_czeka": len(kompan.correspondence.waiting()),
            "poczta_jest": bool(kompan.correspondence.people_list()),
            # Ready texts with recordings: the announcement at the entry and the WIADOMOŚCI button
            **_mail_entry(kompan),
            # For the alarm (tools/stan.py, ablelab-plany #105): technical only, no content
            **_working(kompan)}


def _working(kompan) -> dict:
    """The last mailbox check that worked and the failures since then; the last
    AI answer and the last AI error (the conversation and the search). Times -
    ISO, UTC, since the start of the service; null - not yet / no mailbox."""
    checker = kompan.checker
    ais = [kompan.ai] + ([kompan.search_ai] if kompan.search_ai is not kompan.ai else [])
    oks = [ai.last_ok for ai in ais if ai.last_ok]
    errors = [ai.last_error for ai in ais if ai.last_error]
    return {"mail_checked": checker.checked_at if checker else None,
            "mail_error": checker.error if checker else None,
            "ai_ok": max(oks) if oks else None,
            "ai_error": max(errors, key=lambda e: e["at"]) if errors else None}


def _mail_entry(kompan) -> dict:
    new = kompan.correspondence.new()
    names = list(dict.fromkeys(writer(m) for m in new))
    waiting = len(kompan.correspondence.waiting())
    news = entry_news(kompan.correspondence, new) if names else ""
    if not news:
        # Nothing new, but something put off for later: a reminder (PÓŹNIEJ changes nothing then)
        postponed = kompan.correspondence.postponed()
        if postponed:
            news = postponed_news(list(dict.fromkeys(writer(m) for m in postponed)), len(postponed))
    button = ((f"{MAIL_BUTTON} ({waiting})" if waiting else MAIL_BUTTON)
              if kompan.correspondence.people_list() else "")
    kompan.record_texts([news, button])
    return {"poczta_ogloszenie": {"text": news, "audio": audio_of(kompan.narrator, news, AUDIO_URL)} if news else None,
            "poczta_przycisk": {"text": button, "audio": audio_of(kompan.narrator, button, AUDIO_URL)}
            if button else None}


def _notes() -> dict:
    """CO O MNIE WIESZ: the entries saved by the AI (not the start notes), oldest first."""
    kompan = app.state.kompan
    return {"wpisy": [{"id": e["id"], "tekst": e["tekst"],
                       "przypuszczenie": e["skad"] == GUESS and not e["potwierdzony"],
                       "audio": audio_of(kompan.narrator, e["tekst"], AUDIO_URL)}
                      for e in kompan.notes.entries()]}


@app.get("/v1/kompan/notatki")
def notes() -> dict:
    return _notes()


@app.post("/v1/kompan/notatki/{nid}/usun")
def remove_note(nid: str) -> dict:
    if not (NOTE_ID.fullmatch(nid) and app.state.kompan.notes.remove(nid)):
        raise NotFound(f"Nie ma wpisu {nid!r}.")
    return _notes()


@app.get("/v1/kompan/wiersze")
def poems() -> dict:
    """Saved poems, newest first (docs/kompan.md -> Wiersze); the texts - one by one."""
    return {"wiersze": [{"id": p["id"], "tytul": p["tytul"], "utworzono": p["utworzono"],
                         "zmieniono": p["zmieniono"], "wersje": len(p["wersje"])}
                        for p in app.state.kompan.poems.all()]}


@app.get("/v1/kompan/wiersze/{pid}")
def poem(pid: str) -> dict:
    found = app.state.kompan.poems.get(pid)
    if found is None:
        raise NotFound(f"Nie ma wiersza {pid!r}.")
    return found


@app.get("/v1/kompan/wiersze/{pid}/studio")
def poem_for_studio(pid: str) -> dict:
    """A poem ready for AbleLab Studio: title, text and the narrator's mp3 (base64).
    AP sends it to Wicero itself - nothing goes out from here."""
    found = app.state.kompan.poems.get(pid)
    if found is None:
        raise NotFound(f"Nie ma wiersza {pid!r}.")
    return studio_export(found, app.state.kompan.narrator)


@app.post("/v1/kompan/wiersze/{pid}/usun")
def remove_poem(pid: str) -> dict:
    """USUŃ on the "Wiersze" board (after Tak): the file goes to wiersze/usuniete/."""
    if not app.state.kompan.poems.remove(pid):
        raise NotFound(f"Nie ma wiersza {pid!r}.")
    return poems()


def _fragment(fragment: dict) -> dict:
    return {"id": fragment["id"], "tytul": fragment["tytul"], "tekst": fragment_text(fragment),
            "zdania": fragment["zdania"], "zmieniono": fragment["zmieniono"]}


def _biographer():
    skill = app.state.kompan.biographer
    if skill is None:
        raise NotFound("Biograf jest wyłączony.")
    return skill


@app.get("/v1/kompan/biografia")
def biography() -> dict:
    """The story by chapters; every sentence with the question and the answer it comes from."""
    return {"rozdzialy": [{"tytul": chapter, "fragmenty": [_fragment(f) for f in fragments]}
                          for chapter, fragments in _biographer().biography.chapters().items()]}


@app.post("/v1/kompan/biografia/{fid}/usun")
def remove_fragment(fid: str) -> dict:
    if not _biographer().biography.remove(fid):
        raise NotFound(f"Nie ma fragmentu {fid!r}.")
    return biography()


@app.get("/v1/kompan/nauka")
def learning() -> dict:
    """What was learnt and what waits for a review today."""
    skill = app.state.kompan.teacher
    if skill is None:
        raise NotFound("Nauczyciel jest wyłączony.")
    return {**skill.progress.load(), "do_powtorki": skill.progress.due()}


class Start(BaseModel):
    # The "Wiersze" board: "nowy" - NAPISZ WIERSZ, the id of a saved poem - POPRAW Z KOMPANEM
    # (both: the skill Wiersze, kompan/skills/poems.py); with cel "wyslij" - WYŚLIJ KOMUŚ (a conversation)
    wiersz: str = ""
    cel: Literal["", "wyslij"] = ""
    # A skill other than the conversation: "listy" - NAPISZ LIST (docs/kompan.md -> Listy)
    umiejetnosc: Literal["", "rozmowa", "listy", "gry", "biograf", "nauczyciel"] = ""
    fragment: str = ""  # with "biograf": the id of a saved fragment to change


@app.post("/v1/kompan/rozmowy")
def start(body: Start | None = None) -> dict:
    kompan = app.state.kompan
    if body is not None and body.umiejetnosc == LETTERS:
        return kompan.letters.start().view()
    if body is not None and body.umiejetnosc == games.GAMES:
        return kompan.game_skill.start().view()  # STWÓRZ GRĘ on the games board
    if body is not None and body.umiejetnosc == BIOGRAPHER:
        session = _biographer().fix(body.fragment) if body.fragment else _biographer().start()
        if session is None:
            raise NotFound(f"Nie ma fragmentu {body.fragment!r}.")
        return session.view()
    if body is not None and body.umiejetnosc == TEACHER:
        if kompan.teacher is None:
            raise NotFound("Nauczyciel jest wyłączony.")
        return kompan.teacher.start().view()
    if body is None or not body.wiersz:
        return kompan.new().view()
    if body.wiersz == "nowy":
        return kompan.new_poem().view()
    if body.cel == "wyslij":
        conversation = kompan.send_poem(body.wiersz)
    else:
        conversation = kompan.fix_poem(body.wiersz)
    if conversation is None:
        raise NotFound(f"Nie ma wiersza {body.wiersz!r}.")
    return conversation.view()


@app.get("/v1/kompan/rozmowy/{cid}")
def state(cid: str) -> dict:
    return _conversation(cid).view()


@app.post("/v1/kompan/rozmowy/{cid}/odpowiedz")
def answer(cid: str, body: Answer) -> dict:
    conversation = _conversation(cid)
    conversation.answer(body.opcja)
    return _view(conversation)


@app.post("/v1/kompan/rozmowy/{cid}/wroc")
def back(cid: str) -> dict:
    conversation = _conversation(cid)
    conversation.back()
    return _view(conversation)


@app.post("/v1/kompan/rozmowy/{cid}/powrot")
def come_back(cid: str) -> dict:
    conversation = _conversation(cid)
    conversation.come_back()
    return _view(conversation)


@app.post("/v1/kompan/rozmowy/{cid}/wyjscie")
def leave(cid: str) -> dict:
    conversation = _conversation(cid)
    conversation.leave()
    return _view(conversation)


# --- WIADOMOŚCI (stage 5) ------------------------------------------------------

class MailboxStart(BaseModel):
    tryb: str = "nowe"  # "nowe": the waiting messages one after another; "lista": by person


class Startup(BaseModel):
    startup: bool = False


def _mailbox_view() -> dict:
    """Like a conversation's view (AP shows it the same way). After ODPOWIEDZ:
    the view of the new conversation; at the end: status "koniec"."""
    kompan = app.state.kompan
    mailbox = kompan.mailbox
    kompan.record_texts(mailbox.texts())  # short labels; a message's parts are recorded when it came
    view = mailbox.view()
    if view["status"] == ROZMOWA:  # ODPOWIEDZ, NAPISZ DALEJ: a letter (the skill Listy)
        return kompan.session(view["rozmowa"]).view()
    audio = lambda text: audio_of(kompan.narrator, text, AUDIO_URL)  # noqa: E731
    if view["status"] != POCZTA:
        return {**view, "audio": audio(view.get("tekst", ""))}
    return {"id": "poczta", "status": POCZTA, "tekst": view["tekst"], "audio": audio(view["tekst"]),
            "opcje": [{"numer": n, "tekst": t, "audio": audio(t)} for n, t in enumerate(view["opcje"], 1)],
            "stale": [], "mozna_wrocic": view["mozna_wrocic"], "tytul": ""}


@app.post("/v1/kompan/poczta/start")
def mailbox_start(body: MailboxStart) -> dict:
    app.state.kompan.mailbox.start("lista" if body.tryb == "lista" else "nowe")
    return _mailbox_view()


@app.post("/v1/kompan/poczta/odpowiedz")
def mailbox_answer(body: Answer) -> dict:
    app.state.kompan.mailbox.answer(body.opcja)
    return _mailbox_view()


@app.post("/v1/kompan/poczta/wroc")
def mailbox_back() -> dict:
    app.state.kompan.mailbox.back()
    return _mailbox_view()


@app.post("/v1/kompan/poczta/pozniej")
def mailbox_later() -> dict:
    """PÓŹNIEJ on the announcement at the entry."""
    app.state.kompan.mailbox.later_all()
    return {"ok": True}


@app.post("/v1/kompan/powiadomienia")
def announcements(body: Startup) -> dict:
    """For AP's Notifier (outside Kompan) - the same contract as Wicero's v1/notifications."""
    return {"say": app.state.kompan.correspondence.announcements(body.startup)}


@app.get("/v1/kompan/audio/{name}")
def audio(name: str) -> FileResponse:
    narrator = app.state.kompan.narrator
    path = narrator.cache / name if narrator else None
    if not (RECORDING.fullmatch(name) and path and path.is_file()):
        raise NotFound(f"Nie ma nagrania {name!r}.")
    return FileResponse(path, media_type="audio/wav")
