"""What the creative skills' sessions share (Wiersze, Gry): a conversation
(kompan/rozmowa.py) with its own prompt, schema, AI and costs, one work per
session, and the way back to the conversation it came from.

Started from its own board (NAPISZ WIERSZ, STWÓRZ GRĘ) a session ends with
status END, and AP goes back to that board; started from the conversation
("Napiszmy o tym wiersz", "Zróbmy z tego grę") it goes back there. WRÓĆ on the
first question of a session from the conversation goes back there too, with
nothing made.
"""

from __future__ import annotations

from typing import Callable

from kreator.ai import AI

from ..rozmowa import BLAD, LIMIT, MYSLI, PYTANIE, Conversation, ConversationError, problems, stamp

END = "koniec"  # the work is done or dropped: back to the board or the conversation


class SkillSession(Conversation):
    """One work of a skill. self.setup: {"back_to": the conversation it came
    from and goes back to, or ""} plus what the skill keeps."""
    skill = ""  # the skill's name: the purpose in the AI's log and the key of its state
    prompt = ""
    schema: dict = {}
    nothing_else: dict = {}  # the conversation's fields this AI does not fill
    folds = False  # the work is kept apart; it is not part of the summary of conversations

    def __init__(self, directory, kompan, owner):
        self.owner = owner  # the skill: its AI and settings
        self.setup: dict = {"back_to": ""}
        super().__init__(directory, kompan)

    def _restore(self, saved: dict) -> None:
        super()._restore(saved)
        self.setup = saved.get(self.skill) or self.setup

    def _state(self) -> dict:
        return {**super()._state(), "skill": self.skill, self.skill: self.setup}

    def _ai(self) -> AI:
        return self.owner.ai

    def _begin(self, opening: str, back_to: str, **details) -> None:
        """Called under the lock; the first AI question."""
        self.setup = {**self.setup, "back_to": back_to}
        self.opening = f"{stamp()} {opening}"
        self.log.write(f"{self.skill}_start", powrot=back_to, **details)
        self._ask()

    # --- what differs from a conversation -----------------------------------

    def _ask_ai(self, messages: list[dict], cancelled: Callable[[], bool] | None) -> dict:
        # The notes are in the first message (Conversation._messages), no state of the mail here
        answer = self._ai().ask(self.log, self.skill, self.kompan.system(self.prompt, known=self.told["known"]),
                                messages, self.schema, cancelled=cancelled)
        return {**answer, **self.nothing_else}

    def _problems(self, answer: dict, search: bool, listed: bool) -> list[str]:
        return problems(answer)

    def _news(self) -> str:
        return ""  # what happened meanwhile (messages, mail) is for the conversation

    def _choose(self, message: str) -> None:
        self._tell(message)  # no review of notes here

    def _mail_asked(self, option: str, question: str) -> dict | None:
        return None  # an answer here is about the work

    def _told_changes(self) -> str:
        return ""  # new people, sent messages: told to the conversation, not used up here

    def _old_poem(self) -> bool:
        return False  # never a conversation from before the skill Wiersze

    # --- the end and the way back ---------------------------------------------

    def _finish(self, info: str, ask: bool = True) -> None:
        self.status = END
        self.log.write(f"{self.skill}_koniec", informacja=info)
        self._save()
        conversation = self.kompan.get(self.setup["back_to"]) if self.setup.get("back_to") else None
        if conversation is not None:
            conversation.skill_done(info, ask=ask)  # AP is shown the conversation

    def _way_out(self) -> bool:
        """From a conversation, before the first answer to this AI: WRÓĆ goes back there."""
        return bool(self.setup.get("back_to")) and self._first_question()

    def _first_question(self) -> bool:
        """Nothing answered to this AI yet."""
        return (not self.steps or (self.status == PYTANIE and len(self.steps) < 2)
                or (self.status in (BLAD, LIMIT, MYSLI) and len(self.steps) < 2 and not self.steps[-1]["wybor"]))

    def back(self) -> None:
        with self._lock:
            if self.status != END and self._way_out():
                self._generation += 1  # an AI answer still on its way is not needed
                self.log.write("wroc", tekst="", opcje=[])
                self._finish(self.nothing_made, ask=False)  # the conversation's last screen, no AI asked
                return
        super().back()

    nothing_made = ""  # what the conversation hears when WRÓĆ leaves with nothing made

    def returns_to(self) -> str:
        """The conversation this session goes back to when it ends; "" - none (any more)."""
        return self.setup.get("back_to", "") if self.status != END else ""

    def can_go_back(self) -> bool:
        return self.status != END and (self._way_out() or super().can_go_back())

    def answer(self, number: int) -> None:
        if self.status == END:
            raise ConversationError("Ta sesja jest już zamknięta.")
        super().answer(number)

    def _text(self) -> str:
        return "" if self.status == END else super()._text()

    def _answers(self) -> list[str]:
        return [] if self.status == END else super()._answers()

    def view(self) -> dict:
        came_from = self.kompan.get(self.setup["back_to"]) if self.status == END and self.setup.get("back_to") else None
        if came_from is not None:
            return came_from.view()  # back where the conversation stopped
        return super().view()
