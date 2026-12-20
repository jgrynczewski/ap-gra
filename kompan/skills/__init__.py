"""Kompan's skills and outputs (docs/kompan.md -> Umiejętności).

A skill (conversation, letters, poems, games...) starts from a fixed entry,
the program leads it step by step and its result is a work (a letter, a poem,
a game). An output (send, save, publish in Studio) is what can be done with a
work; the work says which outputs fit it. New skills and outputs are added
next to the old ones, without changing them.
"""

from .base import Output, Outputs, Session, Skill, Skills, Work
from .settings import SkillSettings, load_settings

__all__ = ["Output", "Outputs", "Session", "Skill", "Skills", "Work", "SkillSettings", "load_settings"]
