"""Today's conversation as the skill "rozmowa", without rewriting its inside
(kompan/rozmowa.py)."""

from __future__ import annotations

from ..koszty import CONVERSATION
from .base import Session, Work
from .settings import SkillSettings


class ConversationSkill:
    name = CONVERSATION
    description = "Rozmowa z Kompanem o czymkolwiek."

    def __init__(self, kompan, settings: SkillSettings):
        self.kompan = kompan  # kompan/rozmowa.py: Kompan
        self.settings = settings

    def start(self, context: dict | None = None) -> Session:
        """context: {"opening": "..."} - what the conversation starts with."""
        return self.kompan.new(opening=(context or {}).get("opening", ""))

    def result(self, session: Session) -> Work | None:
        # A conversation has no single work: letters and poems inside it are
        # still sent and saved by the conversation itself
        return None
