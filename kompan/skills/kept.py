"""What Biograf and Nauczyciel share, on top of kompan/skills/session.py: the AI
proposes one thing to keep (a fragment of a story, a lesson) in a field of its
own, the program shows it part by part and asks, and only the person's choice
keeps it. Plus the skill's sessions on disk.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from kreator.ai import AI
from kreator.wspolne import new_id

from ..rozmowa import (NO_POEM, NO_PROPOSAL, NO_SKILL, POEM_LINES, PYTANIE, ConversationError, problems)
from ..poczta import parts
from ..skrzynka import NEXT
from .base import Work
from .session import END, SkillSession
from .settings import SkillSettings

NOTHING_ELSE = {"zapamietaj": [], "pora_na_przeglad": False, "nieaktualne": [], "pora_na_wiadomosc": False,
                "przekaz": NO_PROPOSAL, "szukaj": {"opcja": "", "zapytanie": ""}, "o_osobe": False,
                "podsumowanie": False, "letter": False, "skill": NO_SKILL, "wiersz": NO_POEM}
SENTENCES_CHARS = 600  # 2-3 sentences from the conversation (context["sentences"])
OFFER_SENTENCES = f"pole skill.sentences: 2-3 zdania o tym, o czym ma to być, najwyżej {SENTENCES_CHARS} znaków"


class KeptSession(SkillSession):
    """The proposal waits in the last step ("ai"); step["czesc"] - the part
    shown, step["zapisane"] - the text after keeping it (then only Dalej)."""
    nothing_else = NOTHING_ELSE
    fields: tuple[str, ...] = ()  # the AI's fields the conversation does not know

    def __init__(self, directory: Path, kompan, owner):
        self._extra: dict = {}  # those fields of the AI's last answer (set by _ask_ai, read by _valid_answer)
        super().__init__(directory, kompan, owner)

    # --- what a skill says about its proposal -----------------------------------

    def _proposed(self, answer: dict) -> bool:
        """The answer has something to keep."""
        raise NotImplementedError

    def _proposal_problems(self, answer: dict) -> list[str]:
        raise NotImplementedError

    def _proposal_text(self, answer: dict) -> str:
        """What is shown and read, with the question at the end."""
        raise NotImplementedError

    buttons: tuple[str, ...] = ()  # under the last part

    def _decided(self, chosen: str) -> None:
        """One of the buttons, under the lock."""
        raise NotImplementedError

    # --- the AI's answer ----------------------------------------------------------

    def _ask_ai(self, messages: list[dict], cancelled: Callable[[], bool] | None) -> dict:
        answer = super()._ask_ai(messages, cancelled)
        self._extra = {field: answer[field] for field in self.fields}
        return answer

    def _problems(self, answer: dict, search: bool, listed: bool) -> list[str]:
        if not self._proposed(answer):
            return problems(answer)
        found = self._proposal_problems(answer)  # the AI's text and answers are not shown then
        return found if answer["tytul_rozmowy"].strip() else [*found, "brak tytułu rozmowy"]

    def _valid_answer(self, cancelled=None) -> dict:
        answer = {**super()._valid_answer(cancelled=cancelled), **self._extra}
        if self._proposed(answer):
            answer["opcje"] = []
            self._record([*self._parts(answer), *self.buttons])
        return answer

    # --- the proposal on the screen (no AI) -----------------------------------------

    def _parts(self, answer: dict) -> list[str]:
        return parts(self._proposal_text(answer), POEM_LINES)

    def _waiting(self) -> dict | None:
        """The step with the proposal shown now, or None."""
        if self.status == PYTANIE and self.steps and self._proposed(self.steps[-1]["ai"]):
            return self.steps[-1]
        return None

    def _screen(self, step: dict) -> tuple[str, list[str]]:
        if step.get("zapisane"):
            return step["zapisane"], [NEXT]
        shown = self._parts(step["ai"])
        part = min(step.get("czesc", 0), len(shown) - 1)
        return shown[part], [NEXT] if part < len(shown) - 1 else list(self.buttons)

    def _answer(self, number: int) -> None:
        with self._lock:
            step = self._waiting()
            if step is not None:
                buttons = self._screen(step)[1]
                if not 1 <= number <= len(buttons):
                    raise ConversationError(f"Nie ma opcji {number}.")
                chosen = buttons[number - 1]
                self.log.write("odpowiedz_uzytkownika", numer=number, tekst=chosen)
                if chosen == NEXT and not step.get("zapisane"):
                    step["czesc"] = step.get("czesc", 0) + 1
                    self._shown()
                    self._save()
                else:
                    self._decided(chosen)
                return
            self._own_answer(number)
        super()._answer(number)

    def _own_answer(self, number: int) -> None:
        """Before an ordinary answer goes to the AI (under the lock)."""

    def back(self) -> None:
        with self._lock:
            step = self._waiting()
            if step is not None and step.get("czesc") and not step.get("zapisane"):
                step["czesc"] -= 1  # one screen back
                self._shown()
                self._save()
                return
        super().back()

    def can_go_back(self) -> bool:
        step = self._waiting()
        if step is not None and step.get("zapisane"):
            return False
        return bool(step is not None and step.get("czesc")) or super().can_go_back()

    def _text(self) -> str:
        step = self._waiting()
        return self._screen(step)[0] if step is not None else super()._text()

    def _answers(self) -> list[str]:
        step = self._waiting()
        return self._screen(step)[1] if step is not None else super()._answers()

    def _fixed(self) -> list[str]:
        return [] if self._waiting() is not None else super()._fixed()


class KeptSkill:
    """A skill with its sessions in dane-kompan/<sessions>/<id>/."""
    name = ""
    description = ""
    offer = ""
    offer_hint = ""
    sessions = ""
    session_class: type[KeptSession]

    def __init__(self, kompan, settings: SkillSettings, ai: AI):
        self.kompan = kompan
        self.settings = settings
        self.ai = ai
        self.directory = kompan.data / self.sessions
        self.directory.mkdir(parents=True, exist_ok=True)
        self._sessions: dict[str, KeptSession] = {}

    def opening(self, sentences: str) -> str:
        """The first message to the AI; sentences - from the conversation or ""."""
        raise NotImplementedError

    def get(self, sid: str) -> KeptSession | None:
        with self.kompan._lock:
            found = self._sessions.get(sid)
            if found is None and sid and (self.directory / sid / "stan.json").is_file():
                found = self._sessions[sid] = self.session_class(self.directory / sid, self.kompan, self)
            return found

    def _new(self, opening: str, back_to: str = "", **setup) -> KeptSession:
        with self.kompan._lock:
            session = self.session_class(self.directory / new_id(), self.kompan, self)
            self._sessions[session.id] = session
            with session._lock:
                session.setup.update(setup)
                session._begin(opening, back_to)
            return session

    def start(self, context: dict | None = None) -> KeptSession:
        """From the conversation (context: "sentences", "back_to") or from its own
        entry - then today's unfinished session goes on, so the choices already made are not lost."""
        context = context or {}
        unfinished = None if context else self._unfinished()
        if unfinished is not None:
            unfinished.come_back()
            return unfinished
        sentences = str(context.get("sentences", ""))[:SENTENCES_CHARS].strip()
        return self._new(self.opening(sentences), back_to=str(context.get("back_to", "")))

    def _unfinished(self) -> KeptSession | None:
        today = time.strftime("%Y%m%d")
        for directory in sorted(self.directory.glob(f"{today}*"), reverse=True):
            session = self.get(directory.name)
            if session is not None and session.steps and session.status != END and not session.setup.get("back_to"):
                return session
        return None

    def available(self) -> bool:
        return not self.kompan.costs.over_limit(self.name)

    def offer_problems(self, offer: dict) -> list[str]:
        return [] if 1 <= len(offer["sentences"].strip()) <= SENTENCES_CHARS else [OFFER_SENTENCES]

    def result(self, session: KeptSession) -> Work | None:
        return None  # kept only here; no output (sending, publishing) fits it
