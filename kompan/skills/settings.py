"""The settings of one skill from .env.kompan, one pattern for every skill:
AP_KOMPAN_<SKILL>_MODEL, AP_KOMPAN_<SKILL>_WYSILEK, AP_KOMPAN_<SKILL>_LIMIT_USD.
No entry (or a wrong one) - the default from the code."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Mapping

log = logging.getLogger("kompan")


@dataclass(frozen=True)
class SkillSettings:
    model: str
    effort: str
    limit_usd: float | None = None  # None - only the shared limit of Kompan


def env_name(skill: str, setting: str) -> str:
    return f"AP_KOMPAN_{skill.upper()}_{setting}"


def load_settings(skill: str, defaults: SkillSettings, env: Mapping[str, str] | None = None) -> SkillSettings:
    env = os.environ if env is None else env
    model = env.get(env_name(skill, "MODEL"), "").strip() or defaults.model
    effort = env.get(env_name(skill, "WYSILEK"), "").strip() or defaults.effort
    limit = defaults.limit_usd
    raw = env.get(env_name(skill, "LIMIT_USD"), "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = -1.0
        if value >= 0:
            limit = value
        else:
            log.warning("skill settings: wrong %s=%s, the default stays", env_name(skill, "LIMIT_USD"), raw)
    return SkillSettings(model=model, effort=effort, limit_usd=limit)
