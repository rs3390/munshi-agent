"""Scheduled skills: the cron parser, the scheduler, the morning brief, the outbox."""

import os
import unittest
from dataclasses import replace
from datetime import date, datetime

from munshi import llm
from munshi.config import Config
from munshi.cron import Cron
from munshi.loop import Agent
from munshi.scheduler import tick
from munshi.skills import load_skills, morning_brief
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture
from tests.test_agent import FakeModel

SKILL = """---
name: morning-brief
schedule: 30 7 * * *
status: {status}
---

## Steps
1. Build the brief.
"""

CONTEXT = """# Context

## Next validation milestones

1. **By the end of November 2026:** Conduct 10 customer interviews.
2. Something later.

## Other
"""

QUEUE = (
    "- [ ] 2026-11-09 08:00 | task | draft the investor memo | due: -\n"
    "- [ ] 2026-11-12 18:30 | reminder | inbox/captures/2026-11-12-1830.md | due: 2026-11-13\n"
    "- [ ] 2026-11-10 09:00 | reminder | inbox/captures/2026-11-10-0900.md | due: 2026-11-11\n"
    "- [ ] 2026-11-12 19:00 | reminder | inbox/captures/2026-11-12-1900.md | due: 2026-11-20\n"
    "- [x] 2026-11-01 08:00 | task | done already | due: -\n"
)


def capture(text, due):
    return f"---\ncaptured: x\nkind: reminder\ndue: {due}\nstatus: unfiled\n---\n\n{text}\n"


class CronTest(unittest.TestCase):
    def test_fields(self):
        daily = Cron("30 7 * * *")
        self.assertTrue(daily.matches(datetime(2026, 11, 13, 7, 30)))
        self.assertFalse(daily.matches(datetime(2026, 11, 13, 7, 31)))
        self.assertTrue(Cron("*/15 9-17 * * 1-5").matches(datetime(2026, 11, 13, 9, 45)))  # a Friday
        self.assertFalse(Cron("*/15 9-17 * * 1-5").matches(datetime(2026, 11, 14, 9, 45)))  # Saturday
        self.assertTrue(Cron("0 8 * * 7").matches(datetime(2026, 11, 15, 8, 0)))  # 7 is Sunday
        # Both day fields restricted: either matches.
        self.assertTrue(Cron("0 8 1 * 5").matches(datetime(2026, 11, 13, 8, 0)))

    def test_bad_schedules_are_refused(self):
        for bad in ("30 7 * *", "61 7 * * *", "a b c d e", "*/0 * * * *"):
            with self.assertRaises(ValueError):
                Cron(bad)


class SkillsTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.fx.write("agent/skills/morning-brief/SKILL.md", SKILL.format(status="active"))
        self.fx.write("startup/context.md", CONTEXT)
        self.fx.write("agent/requests.md", REQUESTS_HEADER + QUEUE)
        self.fx.write("inbox/captures/2026-11-12-1830.md", capture("call the night-shift lead", "2026-11-13"))
        self.fx.write("inbox/captures/2026-11-10-0900.md", capture("send the Justin thank-you", "2026-11-11"))
        self.fx.write("inbox/captures/2026-11-12-1900.md", capture("not yet", "2026-11-20"))
        self.model = FakeModel()
        self.model.answer = "Two reminders and the interview milestone matter today."
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir)
        self.agent = Agent(self.cfg, chat=self.model, now=lambda: datetime(2026, 11, 13, 7, 30))

    def unread(self):
        return self.agent.outbox.unread()

    def test_skill_specs_are_read_from_the_brain(self):
        [skill] = load_skills(self.fx.brain)
        self.assertEqual((skill.name, skill.schedule, skill.status), ("morning-brief", "30 7 * * *", "active"))

    def test_brief_is_built_by_code(self):
        text = morning_brief.build(self.fx.brain, date(2026, 11, 13))
        self.assertIn("- Call the night-shift lead (due today)", text)
        self.assertIn("- Send the Justin thank-you (overdue since 11 Nov)", text)
        self.assertNotIn("not yet", text)
        self.assertIn("Conduct 10 customer interviews by 30 Nov: 17 days left.", text)
        self.assertIn("4 waiting. Oldest: draft the investor memo, added 4 days ago.", text)

    def test_reminder_wording_is_trimmed(self):
        self.assertEqual(morning_brief.reminder_text("remind me to email the registrar"), "Email the registrar")
        self.assertEqual(morning_brief.reminder_text("Remind: rent is due"), "Rent is due")
        self.assertEqual(morning_brief.reminder_text("pay the rent"), "Pay the rent")

    def test_oldest_capture_is_named_and_private_is_not(self):
        self.fx.write("agent/requests.md", REQUESTS_HEADER
                      + "- [ ] 2026-11-08 08:00 | capture | inbox/captures/2026-11-12-1830.md | due: -\n")
        self.assertIn('Oldest: capture "call the night-shift lead"', morning_brief.build(self.fx.brain, date(2026, 11, 13)))
        self.fx.write("agent/requests.md", REQUESTS_HEADER
                      + "- [ ] 2026-11-08 08:00 | private | inbox/captures/2026-11-12-1830.md | due: -\n")
        text = morning_brief.build(self.fx.brain, date(2026, 11, 13))
        self.assertIn("Oldest: a private note", text)
        self.assertNotIn("night-shift", text)

    def test_runs_once_at_its_time_with_the_opener(self):
        self.assertEqual(tick(self.agent, datetime(2026, 11, 13, 7, 29)), [])
        self.assertEqual(tick(self.agent, datetime(2026, 11, 13, 7, 30)), ["morning-brief"])
        self.assertEqual(tick(self.agent, datetime(2026, 11, 13, 7, 31)), [])
        [message] = self.unread()
        text = message.read_text()
        self.assertTrue(text.startswith("Morning brief, Fri 13 Nov\n\nTwo reminders"))
        # The opener saw only what code built.
        self.assertIn("Call the night-shift lead", self.model.calls[0]["messages"][1]["content"])
        self.assertEqual(self.model.calls[0]["messages"][0]["content"], self.agent.system())

    def test_catches_up_until_midday_only(self):
        self.assertEqual(tick(self.agent, datetime(2026, 11, 13, 11, 45)), ["morning-brief"])
        self.assertEqual(tick(self.agent, datetime(2026, 11, 14, 12, 15)), [])  # missed: too late
        self.assertEqual(tick(self.agent, datetime(2026, 11, 15, 7, 30)), ["morning-brief"])

    def test_a_restart_does_not_repeat_a_run(self):
        tick(self.agent, datetime(2026, 11, 13, 7, 30))
        again = Agent(self.cfg, chat=self.model, now=lambda: datetime(2026, 11, 13, 7, 32))
        self.assertEqual(tick(again, datetime(2026, 11, 13, 7, 32)), [])

    def test_only_active_skills_run(self):
        self.fx.write("agent/skills/morning-brief/SKILL.md", SKILL.format(status="draft"))
        self.assertEqual(tick(self.agent, datetime(2026, 11, 13, 7, 30)), [])

    def test_failed_opener_still_sends_the_brief(self):
        def broken(*args, **kwargs):
            raise llm.ModelError("down")

        self.agent.chat = broken
        tick(self.agent, datetime(2026, 11, 13, 7, 30))
        text = self.unread()[0].read_text()
        self.assertTrue(text.startswith("Morning brief, Fri 13 Nov\n\nReminders"))

    def test_outbox_command_reads_and_clears(self):
        tick(self.agent, datetime(2026, 11, 13, 7, 30))
        self.assertIn("1 unread in the outbox", self.agent.handle("status").text)
        reply = self.agent.handle("outbox")
        self.assertIn("Morning brief, Fri 13 Nov", reply.text)
        self.assertEqual(self.agent.handle("outbox").text, "Outbox empty.")
        self.assertNotIn("unread", self.agent.handle("status").text)

    def test_outbox_stays_out_of_the_brain(self):
        tick(self.agent, datetime(2026, 11, 13, 7, 30))
        self.assertFalse(str(self.unread()[0]).startswith(str(self.fx.brain)))


if __name__ == "__main__":
    unittest.main()
