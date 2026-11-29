"""The menu, the numbered open list, ticking with done, and the evening check-in."""

import os
import unittest
from dataclasses import replace
from datetime import date, datetime

from munshi import checklist
from munshi.config import Config
from munshi.guard import GuardError, WriteGuard, only_appends_and_ticks, ticked
from munshi.loop import MENU, Agent, split_prefix
from munshi.scheduler import tick
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture, git
from tests.test_agent import FakeModel

NOW = datetime(2026, 11, 13, 20, 30)
TASK = "- [ ] 2026-11-09 08:00 | task | draft the investor memo | due: -"
REMIND = "- [ ] 2026-11-12 18:30 | reminder | inbox/captures/2026-11-12-1830.md | due: 2026-11-13"
PRIVATE = "- [ ] 2026-11-13 09:00 | private | inbox/captures/2026-11-13-0900.md | due: -"
CAPTURE = "- [ ] 2026-11-13 10:00 | capture | inbox/captures/2026-11-13-1000.md | due: -"
DONE = "- [x] 2026-11-01 08:00 | task | done already | due: -"
QUEUE = "\n".join([DONE, TASK, REMIND, PRIVATE, CAPTURE]) + "\n"

SKILL = """---
name: evening-checkin
schedule: 30 20 * * *
status: active
---
"""


class CheckinTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.fx.write("agent/requests.md", REQUESTS_HEADER + QUEUE)
        self.fx.write("inbox/captures/2026-11-12-1830.md",
                      "---\nkind: reminder\n---\n\nremind me to call the night-shift lead\n")
        self.fx.write("inbox/captures/2026-11-13-0900.md", "---\nkind: private\n---\n\nsecret words\n")
        self.fx.write("agent/skills/evening-checkin/SKILL.md", SKILL)
        git(self.fx.brain, "add", "-A")
        git(self.fx.brain, "commit", "-q", "-m", "queue")
        self.model = FakeModel()
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir, push=True)
        self.agent = Agent(self.cfg, chat=self.model, now=lambda: NOW)

    def queue(self):
        return self.fx.read("agent/requests.md")

    # --- the menu ------------------------------------------------------------

    def test_greetings_get_the_menu_without_the_model(self):
        for text in ("hi", "Hi!", "hello Bob", "menu", "help", "namaste"):
            reply = self.agent.handle(text)
            self.assertEqual(reply.text, MENU, text)
        self.assertEqual(self.model.calls, [])

    def test_a_greeting_with_a_request_is_not_the_menu(self):
        self.assertEqual(split_prefix("hi, what did I note about Anthropic")[0], "agent")
        self.assertEqual(split_prefix("help me draft the memo")[0], "agent")

    # --- open and done -------------------------------------------------------

    def test_open_lists_todos_then_notes(self):
        # Notes joined the list 2026-11-22, after the to-dos, so they can be seen and cleared on Signal.
        self.fx.write("inbox/captures/2026-11-13-1000.md", "---\nkind: capture\n---\n\nthe registrar said January\n")
        reply = self.agent.handle("open")
        self.assertEqual(
            reply.text.split("\n\n")[0],
            "To-dos\n"
            "1. draft the investor memo\n"
            "2. Call the night-shift lead (due today)\n"
            "3. A private item (new today)",
        )
        self.assertEqual(reply.text.split("\n\n")[1], "Notes (1)\n4. the registrar said January (new today)")
        self.assertNotIn("secret words", reply.text)
        self.assertEqual(self.model.calls, [])

    def test_done_ticks_the_lines_shown_and_pushes(self):
        self.agent.handle("open")
        reply = self.agent.handle("done 1 3")
        self.assertIn("Ticked:\n- draft the investor memo\n- A private item", reply.text)
        self.assertIn("2 waiting.", reply.text)  # the reminder and the capture
        text = self.queue()
        self.assertIn(ticked(TASK, date(2026, 11, 13)), text)
        self.assertIn(ticked(PRIVATE, date(2026, 11, 13)), text)
        self.assertIn(REMIND, text)
        self.assertIn(CAPTURE, text)
        self.assertIn("ticked 2 the founder marked done", self.fx.remote_log("agent")[0])
        self.assertEqual(self.fx.remote_file("agent", "agent/requests.md"), text)

    def test_done_again_says_already_done(self):
        self.agent.handle("open")
        self.agent.handle("done 1")
        reply = self.agent.handle("done 1, 7")
        self.assertIn("1 was already done.", reply.text)
        self.assertIn("No 7 on the last list.", reply.text)

    def test_numbers_keep_their_meaning_when_the_queue_grows(self):
        self.agent.handle("open")
        self.agent.handle("note a new thought")  # added after the list was shown
        self.agent.handle("done 2")
        self.assertIn(ticked(REMIND, date(2026, 11, 13)), self.queue())

    def test_done_before_open_asks_for_the_list(self):
        reply = self.agent.handle("done 1")
        self.assertIn("Send open first", reply.text)
        self.assertNotIn("- [x] 2026-11-09", self.queue())

    def test_done_all_and_paused(self):
        self.agent.handle("open")
        self.agent.handle("stop")
        self.assertIn("Paused", self.agent.handle("done all").text)
        self.agent.handle("resume")
        self.agent.handle("done all")
        self.assertEqual(checklist.todo_lines(self.fx.brain), [])
        self.assertIn(CAPTURE, self.queue())  # notes are never cleared in bulk

    def test_done_in_a_sentence_goes_to_the_model(self):
        self.model.will_say("capture")
        self.agent.handle("done with the case, it was great")
        self.assertEqual(len(self.model.calls), 1)

    # --- the guard ------------------------------------------------------------

    def test_guard_ticks_only_tickable_lines_present_once(self):
        guard = WriteGuard(self.fx.brain)
        day = date(2026, 11, 13)
        skill = "- [ ] 2026-11-13 11:00 | skill | a weekly digest | due: -"
        self.fx.write("agent/requests.md", self.queue() + skill + "\n")
        with self.assertRaises(GuardError):
            guard.tick_request(skill, day)  # skills are designed in a session
        with self.assertRaises(GuardError):
            guard.tick_request(TASK, day, "deleted")  # only done, dropped or replaced
        with self.assertRaises(GuardError):
            guard.tick_request(TASK, day, "replaced", "somewhere/else.md")  # must point to its new line
        with self.assertRaises(GuardError):
            guard.tick_request("- [ ] 2026-11-09 08:00 | task | not in the file | due: -", day)
        with self.assertRaises(GuardError):
            guard.tick_request(DONE, day)  # already ticked
        self.fx.write("agent/requests.md", self.queue() + TASK + "\n")
        with self.assertRaises(GuardError):
            guard.tick_request(TASK, day)  # twice: which one?

    def test_commit_refuses_any_other_edit(self):
        guard = WriteGuard(self.fx.brain)
        day = date(2026, 11, 13)
        skill = "- [ ] 2026-11-13 11:00 | skill | a weekly digest | due: -"
        self.fx.write("agent/requests.md", self.queue() + skill + "\n")
        git(self.fx.brain, "commit", "-q", "-am", "a skill line")
        bad = [
            self.queue().replace("draft the investor memo", "something else"),
            self.queue().replace(TASK + "\n", ""),
            self.queue().replace(TASK, ticked(TASK, day) + " and more"),
            self.queue().replace(skill, ticked(skill, day)),
            self.queue().replace(TASK, ticked(TASK, day, "replaced", "inbox/captures/../x.md")),
            self.queue().replace(TASK, TASK.replace("- [ ]", "- [x]")),
            self.queue() + "anything at all\n",
        ]
        for text in bad:
            self.fx.write("agent/requests.md", text)
            with self.assertRaises(GuardError, msg=text):
                guard.commit_requests("Bob: test")
        git(self.fx.brain, "checkout", "--", "agent/requests.md")

    def test_the_check_itself(self):
        day = date(2026, 11, 13)
        old = REQUESTS_HEADER + QUEUE
        self.assertEqual(only_appends_and_ticks(old, old.replace(TASK, ticked(TASK, day)) + REMIND + "\n"), "")
        self.assertTrue(only_appends_and_ticks(old, old.replace(REMIND, ticked(TASK, day))))

    # --- the evening check-in -------------------------------------------------

    def test_evening_checkin_is_scheduled_and_numbered(self):
        self.assertEqual(tick(self.agent, NOW), ["evening-checkin"])
        [message] = self.agent.outbox.take()
        self.assertTrue(message.startswith("Evening check. 3 open, 1 new today."))
        self.assertIn("2. Call the night-shift lead (due today)", message)
        self.assertIn("done 1 3", message)
        reply = self.agent.handle("done 2")  # answers the check-in without sending open
        self.assertIn("Call the night-shift lead", reply.text)

    def test_evening_checkin_with_nothing_open(self):
        self.fx.write("agent/requests.md", REQUESTS_HEADER + DONE + "\n" + CAPTURE + "\n")
        tick(self.agent, NOW)
        self.assertEqual(
            self.agent.outbox.take(), ["Evening check: nothing open. A clear day.\n\nAnd 1 note. Send open to see them."]
        )


if __name__ == "__main__":
    unittest.main()
