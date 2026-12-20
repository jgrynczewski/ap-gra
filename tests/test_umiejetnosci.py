"""kompan/skills: settings from .env, the shared and the skill's own limit,
old cost entries, the registries of skills and outputs. No real AI."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kompan.koszty import CONVERSATION, Costs  # noqa: E402
from kompan.skills import Outputs, Skill, SkillSettings, Skills, Work, load_settings  # noqa: E402
from kompan.skills.conversation import ConversationSkill  # noqa: E402
from kompan.skills.outputs import SaveOutput, SendOutput  # noqa: E402
from kompan.wiersze import Poems  # noqa: E402

DEFAULTS = SkillSettings(model="claude-opus-5-5", effort="medium")
NOON = datetime.now(timezone.utc)  # engine/log.py writes the real time
# 1 USD with Opus 5.5: 250000 input tokens at 4 USD per million
ONE_USD = SimpleNamespace(input_tokens=250_000, output_tokens=0)


def costs(limit=5.0, **skill_limits):
    return Costs(Path(tempfile.mkdtemp()) / "koszty.jsonl", limit, lambda: NOON, skill_limits=skill_limits)


class SettingsTest(unittest.TestCase):
    def test_defaults_without_entries(self):
        self.assertEqual(load_settings("listy", DEFAULTS, env={}), DEFAULTS)

    def test_from_env(self):
        env = {"AP_KOMPAN_LISTY_MODEL": "claude-sonnet-5-5", "AP_KOMPAN_LISTY_WYSILEK": "low",
               "AP_KOMPAN_LISTY_LIMIT_USD": "1.5", "AP_KOMPAN_ROZMOWA_MODEL": "claude-haiku-5-5"}
        self.assertEqual(load_settings("listy", DEFAULTS, env=env),
                         SkillSettings(model="claude-sonnet-5-5", effort="low", limit_usd=1.5))

    def test_a_wrong_limit_keeps_the_default(self):
        for raw in ("dużo", "-1", " "):
            with self.subTest(raw=raw):
                settings = load_settings("listy", SkillSettings("m", "e", 2.0), env={"AP_KOMPAN_LISTY_LIMIT_USD": raw})
                self.assertEqual(settings.limit_usd, 2.0)

    def test_conversation_defaults_are_todays_settings(self):
        # kompan/app.py passes AP_KOMPAN_MODEL / AP_KOMPAN_EFFORT as the defaults
        self.assertEqual(load_settings(CONVERSATION, SkillSettings("claude-x", "high"), env={}),
                         SkillSettings("claude-x", "high", None))


class LimitsTest(unittest.TestCase):
    def test_entries_carry_the_skill(self):
        c = costs()
        c.for_skill("listy")("claude-opus-5-5", ONE_USD)
        c.add("claude-opus-5-5", ONE_USD)
        self.assertEqual([e["skill"] for e in c.log.entries()], ["listy", CONVERSATION])

    def test_the_shared_limit_stops_every_skill(self):
        c = costs(limit=2.0, listy=10.0)
        c.add("claude-opus-5-5", ONE_USD, "listy")
        c.add("claude-opus-5-5", ONE_USD, CONVERSATION)
        self.assertTrue(c.over_limit())
        self.assertTrue(c.over_limit("listy"))
        self.assertTrue(c.over_limit(CONVERSATION))
        self.assertTrue(c.over_limit("wiersze"))

    def test_a_skills_own_limit_stops_only_that_skill(self):
        c = costs(limit=5.0, listy=1.0)
        c.add("claude-opus-5-5", ONE_USD, "listy")
        self.assertTrue(c.over_limit("listy"))
        self.assertFalse(c.over_limit(CONVERSATION))
        self.assertFalse(c.over_limit())

    def test_other_skills_do_not_use_up_a_skills_own_limit(self):
        c = costs(limit=5.0, listy=1.5)
        c.add("claude-opus-5-5", ONE_USD, CONVERSATION)
        c.add("claude-opus-5-5", ONE_USD, CONVERSATION)
        self.assertFalse(c.over_limit("listy"))

    def test_old_entries_count_to_the_shared_limit_and_the_conversation(self):
        c = costs(limit=5.0, rozmowa=1.0, listy=1.0)
        c.log.path.write_text(json.dumps({"czas": NOON.isoformat(), "rodzaj": "koszt", "model": "claude-opus-5-5",
                                          "usd": 1.0}) + "\n", encoding="utf-8")
        self.assertEqual(c.today(), 1.0)
        self.assertEqual(c.today(CONVERSATION), 1.0)
        self.assertEqual(c.today("listy"), 0)
        self.assertTrue(c.over_limit(CONVERSATION))
        self.assertFalse(c.over_limit("listy"))

    def test_answers_left_the_nearer_limit(self):
        c = costs(limit=10.0, listy=3.0)
        c.add("claude-opus-5-5", ONE_USD, "listy")
        self.assertEqual(c.answers_left(skill="listy"), 2)  # own: 3 - 1
        self.assertEqual(c.answers_left(), 9)  # shared: 10 - 1
        c = costs(limit=2.0, listy=3.0)
        c.add("claude-opus-5-5", ONE_USD, "listy")
        self.assertEqual(c.answers_left(skill="listy"), 1)  # shared: 2 - 1


class RegistryTest(unittest.TestCase):
    def test_conversation_is_a_skill(self):
        started = []
        kompan = SimpleNamespace(new=lambda opening="": started.append(opening) or "rozmowa-1")
        skill = ConversationSkill(kompan, DEFAULTS)
        self.assertIsInstance(skill, Skill)
        skills = Skills([skill])
        self.assertIs(skills.get(CONVERSATION), skill)
        self.assertEqual(skill.start({"opening": "O liście"}), "rozmowa-1")
        skill.start()
        self.assertEqual(started, ["O liście", ""])
        self.assertIsNone(skill.result(None))
        with self.assertRaises(ValueError):
            skills.add(ConversationSkill(kompan, DEFAULTS))

    def test_a_work_goes_only_to_the_outputs_it_declares(self):
        sent = []
        outbox = SimpleNamespace(add=lambda user, people, text, session, **rest: sent.append(
            (user, people, text, session, rest["title"])) or ["m1"])
        poems = Poems(Path(tempfile.mkdtemp()))
        outputs = Outputs([SendOutput(outbox, lambda: "Użytkownik"), SaveOutput(poems)])
        person = {"imie": "Ania", "email": "ania@example.com"}
        letter = Work("letter", "Spotkanie", "Spotkajmy się.", ("send",), {"people": [person]})
        self.assertEqual([o.name for o in outputs.for_work(letter)], ["send"])
        self.assertEqual(outputs.deliver("send", letter, "r1"), ["m1"])
        self.assertEqual(sent, [("Użytkownik", [person], "Spotkajmy się.", "r1", "Spotkanie")])
        with self.assertRaises(ValueError):
            outputs.deliver("save", letter, "r1")
        poem = Work("poem", "Zima", "Biało.", ("save", "send", "publish"))
        self.assertEqual([o.name for o in outputs.for_work(poem)], ["save", "send"])  # publish: #61
        saved, again = outputs.deliver("save", poem, "r1")
        self.assertEqual((saved["tytul"], saved["tekst"], again), ("Zima", "Biało.", False))


if __name__ == "__main__":
    unittest.main()
