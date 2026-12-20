"""The outputs on top of what Kompan already has: sending a message (the
outbox, kompan/wiadomosci.py) and saving a poem (kompan/wiersze.py)."""

from __future__ import annotations

from typing import Callable

from .base import Work

SEND = "send"
SAVE = "save"
PUBLISH = "publish"  # publishing in Studio, ablelab-plany #61


class SendOutput:
    """Wyślij: the work as a message. work.data["people"]: [{"imie", "email"}];
    optionally "reply", "proposal", "copy" as in Outbox.add."""
    name = SEND

    def __init__(self, outbox, user: Callable[[], str]):
        self.outbox = outbox
        self.user = user  # the user's name, People.user

    def deliver(self, work: Work, session: str) -> list[dict]:
        data = work.data
        return self.outbox.add(self.user(), data.get("people", []), work.text, session, title=work.title,
                               reply=data.get("reply"), proposal=data.get("proposal", ""),
                               copy=data.get("copy", ()))


class SaveOutput:
    """Zapisz: a poem to the saved ones. work.data["fixing"] - the id of the
    poem it is a new version of (optional). Returns (the poem, a new version?)."""
    name = SAVE

    def __init__(self, poems):
        self.poems = poems

    def deliver(self, work: Work, session: str) -> tuple[dict, bool]:
        if work.kind != "poem":
            raise ValueError(f"only a poem can be saved, not a {work.kind}")
        return self.poems.save(work.title, work.text, session, work.data.get("fixing", ""))
