"""Today's conversation as the skill "rozmowa", without rewriting its inside
(kompan/rozmowa.py)."""

from __future__ import annotations

from ..koszty import CONVERSATION
from .base import Session, Work
from .settings import SkillSettings


class ConversationSkill:
    name = CONVERSATION
    description = "Rozmowa z Kompanem o czymkolwiek."
    offer = ""  # the conversation is not proposed from another skill (yet)
    offer_hint = ""

    def __init__(self, kompan, settings: SkillSettings):
        self.kompan = kompan  # kompan/rozmowa.py: Kompan
        self.settings = settings

    def start(self, context: dict | None = None) -> Session:
        """context: {"opening": "..."} - what the conversation starts with."""
        return self.kompan.new(opening=(context or {}).get("opening", ""))

    def available(self) -> bool:
        return True

    def offer_problems(self, offer: dict) -> list[str]:
        return []

    def result(self, session: Session) -> Work | None:
        # A conversation has no single work: letters go to Listy, poems inside
        # it are still saved (and sent) by the conversation itself
        return None
