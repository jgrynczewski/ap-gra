"""The interfaces of skills and outputs, and their small registries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .settings import SkillSettings


@dataclass(frozen=True)
class Work:
    """The result of a skill. kind: "letter", "poem", "game"...; outputs: the
    names of the outputs that fit it (Output.name); data: what an output needs
    besides the text (recipients, the id of a saved poem...)."""
    kind: str
    title: str
    text: str
    outputs: tuple[str, ...] = ()
    data: dict = field(default_factory=dict)


@runtime_checkable
class Session(Protocol):
    """One run of a skill, led step by step by the program (e.g. a conversation)."""
    id: str

    def view(self) -> dict:
        """What AP shows now: the text and the buttons."""

    def answer(self, number: int) -> None:
        """The button the user chose (1, 2, ...)."""


@runtime_checkable
class Skill(Protocol):
    name: str  # also the part of the settings' names: AP_KOMPAN_<NAME>_MODEL
    description: str  # one sentence, for the AI of the conversation, to propose this skill
    offer: str  # the answer the conversation adds to propose it ("Napisz o tym list"); "" - never
    offer_hint: str  # what the AI needs to fill the proposal (Listy: the topics); short
    settings: SkillSettings

    def available(self) -> bool:
        """It can work now (e.g. Listy: someone to write to); only then proposed."""

    def offer_problems(self, offer: dict) -> list[str]:
        """What breaks the skill's rules in the conversation's proposal (field
        "skill": name, people, topic, sentences); [] - fine."""

    def start(self, context: dict | None = None) -> Session:
        """context - what another skill passes on (who to, what about, a few
        sentences, "back_to": the conversation to go back to at the end); None -
        started from its own button."""

    def result(self, session: Session) -> Work | None:
        """The work of the session; None - nothing (yet)."""


@runtime_checkable
class Output(Protocol):
    name: str  # "send", "save", "publish"...

    def deliver(self, work: Work, session: str) -> Any:
        """Does it with the work; session - the id of the session it came from."""


class Skills:
    """The skills Kompan has, by name."""

    def __init__(self, skills: list[Skill] = ()):
        self._skills: dict[str, Skill] = {}
        for skill in skills:
            self.add(skill)

    def add(self, skill: Skill) -> None:
        if skill.name in self._skills:
            raise ValueError(f"skill {skill.name} twice")
        self._skills[skill.name] = skill

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def all(self) -> list[Skill]:
        return list(self._skills.values())


class Outputs:
    """The outputs Kompan has, by name."""

    def __init__(self, outputs: list[Output] = ()):
        self._outputs = {output.name: output for output in outputs}

    def get(self, name: str) -> Output | None:
        return self._outputs.get(name)

    def for_work(self, work: Work) -> list[Output]:
        """The outputs the work declares and Kompan has, in the work's order."""
        return [self._outputs[name] for name in work.outputs if name in self._outputs]

    def deliver(self, name: str, work: Work, session: str) -> Any:
        if name not in work.outputs:
            raise ValueError(f"output {name} does not fit a {work.kind}")
        output = self.get(name)
        if output is None:
            raise ValueError(f"no output {name}")
        return output.deliver(work, session)
