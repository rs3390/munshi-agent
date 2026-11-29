"""Notes and to-dos on Signal, reminder times and pings, check-in replies,
and the bare-date follow-up. Added 2026-11-22.

The messages are the founder's own, from his first week (inbox/captures).
"""

import os
import re
import unittest
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from munshi import checklist, queue_edits
from munshi.config import Config
from munshi.dates import due_field, find_due, parse_due_field
from munshi.guard import GuardError, WriteGuard, only_appends_and_ticks, ticked
from munshi.loop import Agent
from munshi.skills import morning_brief
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture, git
from tests.test_agent import FakeModel

TASK = "- [ ] 2026-11-11 15:16 | task | draft a thank you note to my professor | due: -"
SLURP = "- [ ] 2026-11-15 20:32 | reminder | inbox/captures/2026-11-15-2032.md | due: -"
REGISTRAR = "- [ ] 2026-11-11 15:14 | reminder | inbox/captures/2026-11-11-1514-2.md | due: 2026-11-12"
PRIVATE = "- [ ] 2026-11-12 09:00 | private | inbox/captures/2026-11-12-0900.md | due: -"
NONE_BOB = "- [ ] 2026-11-13 20:51 | capture | inbox/captures/2026-11-13-2051.md | due: -"
LAURA = "- [ ] 2026-11-13 20:14 | capture | inbox/captures/2026-11-13-2014.md | due: -"
JUSTIN = "- [ ] 2026-11-21 22:34 | capture | inbox/captures/2026-11-21-2234.md | due: -"
QUEUE = "\n".join([REGISTRAR, TASK, PRIVATE, LAURA, NONE_BOB, SLURP, JUSTIN]) + "\n"

CAPTURES = {
    "2026-11-11-1514-2.md": ("reminder", "remind me to email the registrar tomorrow"),
    "2026-11-12-0900.md": ("private", "the private words"),
    "2026-11-13-2014.md": ("capture", "email Laura the PLC data"),
    "2026-11-13-2051.md": ("capture", "None Bob"),
    "2026-11-15-2032.md": ("reminder", "Remind book a private room at Slurp Theory or a different place for dinner :)"),
    "2026-11-21-2234.md": ("capture", "told Justin I'd send the deck on Fri"),
}


class Clock:
    def __init__(self, when):
        self.when = when

    def __call__(self):
        return self.when


class QueueTest(unittest.TestCase):
    """Sunday 22 Nov 2026, 10:00, with the founder's real queue."""

    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.fx.write("agent/requests.md", REQUESTS_HEADER + QUEUE)
        for name, (kind, text) in CAPTURES.items():
            self.fx.write(f"inbox/captures/{name}", f"---\nkind: {kind}\n---\n\n{text}\n")
        git(self.fx.brain, "add", "-A")
        git(self.fx.brain, "commit", "-q", "-m", "queue")
        self.model = FakeModel()
        self.clock = Clock(datetime(2026, 11, 22, 10, 0))
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir, push=True)
        self.agent = Agent(self.cfg, chat=self.model, now=self.clock)

    def queue(self):
        return self.fx.read("agent/requests.md")

    def pushed(self):
        return self.fx.remote_file("agent", "agent/requests.md")

    def last_line(self):
        return [line for line in self.queue().splitlines() if line.startswith("- ")][-1]

    def capture(self, line):
        return self.fx.read(line.split(" | ")[2])

    # --- F: see the notes ------------------------------------------------------

    def test_open_shows_todos_then_notes_newest_first(self):
        text = self.agent.handle("open").text
        todos, notes = text.split("\n\n")[:2]
        self.assertEqual(
            todos,
            "To-dos\n"
            "1. Email the registrar tomorrow (overdue since 12 Nov)\n"
            "2. draft a thank you note to my professor\n"
            "3. A private item\n"
            "4. Book a private room at Slurp Theory or a different place for dinner :)",
        )
        self.assertEqual(
            notes,
            "Notes (3)\n"
            "5. told Justin I'd send the deck on Fri (21 Nov)\n"
            "6. None Bob (13 Nov)\n"
            "7. email Laura the PLC data (13 Nov)",
        )
        self.assertNotIn("the private words", text)
        self.assertIn("drop 4", text)
        self.assertEqual(self.model.calls, [])

    def test_show_gives_the_whole_text_private_included(self):
        self.agent.handle("open")
        self.assertEqual(
            self.agent.handle("show 7").text,
            "7. capture, added 13 Nov\n\nemail Laura the PLC data",
        )
        self.assertIn("the private words", self.agent.handle("show 3").text)
        self.assertIn("No 9 on the last list.", self.agent.handle("show 9").text)
        self.assertEqual(self.queue(), REQUESTS_HEADER + QUEUE)  # show writes nothing

    # --- F: drop ---------------------------------------------------------------

    def test_drop_ticks_as_dropped_and_pushes(self):
        self.agent.handle("open")
        reply = self.agent.handle("drop 6")
        self.assertIn("Dropped:\n- None Bob", reply.text)
        self.assertIn(ticked(NONE_BOB, date(2026, 11, 22), "dropped"), self.queue())
        self.assertIn(" | done 2026-11-22 -> dropped (founder)", self.pushed())
        self.assertIn("None Bob", self.fx.read("inbox/captures/2026-11-13-2051.md"))  # the file stays
        self.assertIn("6 was already done", self.agent.handle("drop 6").text)

    def test_drop_needs_a_list_from_today(self):
        self.assertIn("Send open first", self.agent.handle("drop 6").text)
        self.agent.handle("open")
        self.clock.when += timedelta(hours=25)
        self.assertIn("Send open again", self.agent.handle("drop 6").text)
        self.assertEqual(self.queue(), REQUESTS_HEADER + QUEUE)

    def test_drop_in_a_sentence_is_a_message(self):
        self.model.will_say("capture")
        self.agent.handle("drop the idea of a second Pi")
        self.assertEqual(len(self.model.calls), 1)

    def test_done_works_on_a_note(self):
        self.agent.handle("open")
        self.agent.handle("done 5")
        self.assertIn(ticked(JUSTIN, date(2026, 11, 22)), self.queue())

    # --- F: edit ---------------------------------------------------------------

    def test_edit_a_note_replaces_it(self):
        self.agent.handle("open")
        reply = self.agent.handle("edit 7 email Laura the PLC data notes before Tuesday")
        self.assertIn("Changed 7:", reply.text)
        new = self.last_line()
        self.assertTrue(new.startswith("- [ ] 2026-11-22 10:00 | capture | inbox/captures/2026-11-22-1000.md | due: -"))
        self.assertIn(
            ticked(LAURA, date(2026, 11, 22), "replaced", "inbox/captures/2026-11-22-1000.md"), self.queue()
        )
        body = self.capture(new)
        self.assertIn("replaces: inbox/captures/2026-11-13-2014.md", body)
        self.assertIn("email Laura the PLC data notes before Tuesday", body)
        self.assertEqual(self.pushed(), self.queue())
        # The number still means the same item.
        self.assertIn("before Tuesday", self.agent.handle("show 7").text)

    def test_edit_a_task_adds_a_task_line(self):
        self.agent.handle("open")
        self.agent.handle("edit 2 draft a thank you note to Justin")
        self.assertTrue(self.last_line().startswith("- [ ] 2026-11-22 10:00 | task | draft a thank you note to Justin"))
        self.assertIn(ticked(TASK, date(2026, 11, 22), "replaced", "task added 2026-11-22 10:00"), self.queue())

    def test_edit_a_reminder_keeps_its_date_unless_a_new_one_is_named(self):
        self.agent.handle("open")
        self.agent.handle("edit 1 email the registrar about the January forms")
        self.assertTrue(self.last_line().endswith("| due: 2026-11-12"))
        self.agent.handle("edit 1 email the registrar on monday at 9am")
        self.assertTrue(self.last_line().endswith("| due: 2026-11-23 09:00"))

    # --- F: remind N -----------------------------------------------------------

    def test_remind_a_note_with_a_day_and_time(self):
        self.agent.handle("open")
        reply = self.agent.handle("remind 5 fri 9am")
        self.assertIn("Fri 27 Nov 09:00", reply.text)
        new = self.last_line()
        self.assertIn("| reminder | inbox/captures/2026-11-22-1000.md | due: 2026-11-27 09:00", new)
        self.assertIn("told Justin I'd send the deck on Fri", self.capture(new))
        self.assertIn("replaced by inbox/captures/2026-11-22-1000.md", self.queue())

    def test_remind_with_a_number_in_a_sentence_is_a_new_reminder(self):
        self.agent.handle("open")
        self.agent.handle("remind 2 people tomorrow about the dinner")
        self.assertIn("| reminder | inbox/captures/2026-11-22-1000.md | due: 2026-11-23", self.last_line())
        self.assertIn(TASK, self.queue())  # item 2 untouched

    def test_a_private_item_stays_private_when_rescheduled(self):
        self.agent.handle("open")
        self.agent.handle("remind 3 tomorrow")
        self.assertIn("| private | inbox/captures/2026-11-22-1000.md | due: 2026-11-23", self.last_line())

    # --- A: check-in replies ---------------------------------------------------

    def test_none_after_the_checkin_saves_nothing(self):
        self.agent.handle("open")
        for text in ("None Bob", "None :(", ":/", "nothing yet", "none"):
            before = self.queue()
            reply = self.agent.handle(text)
            self.assertIn("Nothing ticked", reply.text, text)
            self.assertEqual(self.queue(), before, text)
        self.assertEqual(self.model.calls, [])

    def test_none_long_after_a_list_is_sorted_as_usual(self):
        self.agent.handle("open")
        self.clock.when += timedelta(hours=5)
        self.model.will_say("capture")
        self.agent.handle("none")
        self.assertEqual(len(self.model.calls), 1)

    def test_done_in_words_ticks_the_item_it_names(self):
        reply = self.agent.handle("Done email the registrar tomorrow")
        self.assertIn("Ticked:\n- Email the registrar tomorrow", reply.text)
        self.assertIn(ticked(REGISTRAR, date(2026, 11, 22)), self.queue())
        self.assertEqual(self.model.calls, [])

    def test_done_in_words_that_fit_two_asks_which(self):
        self.fx.write("inbox/captures/2026-11-21-2234.md", "---\nkind: capture\n---\n\nemail Laura the deck\n")
        reply = self.agent.handle("done email laura")
        self.assertIn("Which one?", reply.text)
        self.assertEqual(self.queue(), REQUESTS_HEADER + QUEUE)
        self.agent.handle("done 1")  # numbers from the short list just shown
        self.assertEqual(self.queue().count("- [x]"), 1)

    # --- B: times and pings ----------------------------------------------------

    def test_a_reminder_at_5pm_is_today_at_17_00(self):
        self.clock.when = datetime(2026, 11, 18, 13, 48)
        reply = self.agent.handle("remind me at 5pm to read a book on great software engineering practices")
        self.assertIn("Wed 18 Nov 17:00", reply.text)
        self.assertTrue(self.last_line().endswith("| due: 2026-11-18 17:00"))

    def test_a_sorted_reminder_keeps_its_time(self):
        self.model.will_say("reminder")
        self.agent.handle("call the dentist at 4pm")
        self.assertTrue(self.last_line().endswith("| due: 2026-11-22 16:00"))

    def test_a_timed_reminder_is_pinged_once_then_done_ticks_it(self):
        self.agent.handle("remind me in 2 hours to call Justin")
        line = self.last_line()
        self.assertEqual(queue_edits.ping_due(self.agent, datetime(2026, 11, 22, 11, 59)), [])
        self.assertEqual(queue_edits.ping_due(self.agent, datetime(2026, 11, 22, 12, 0)), [line])
        self.assertEqual(queue_edits.ping_due(self.agent, datetime(2026, 11, 22, 12, 1)), [])
        [message] = self.agent.outbox.take()
        self.assertEqual(message, "Reminder, 12:00: Call Justin\n\nReply done when it's done.")
        self.clock.when = datetime(2026, 11, 22, 12, 5)
        reply = self.agent.handle("done")
        self.assertIn("Call Justin", reply.text)
        self.assertIn(ticked(line, date(2026, 11, 22)), self.queue())

    def test_a_late_ping_says_so_and_a_very_late_one_is_skipped(self):
        self.agent.handle("remind me at 11am to call Justin")
        self.agent.handle("remind me tomorrow at 6am to run")
        queue_edits.ping_due(self.agent, datetime(2026, 11, 22, 12, 30))
        self.assertIn("(was due 11:00)", self.agent.outbox.take()[0])
        self.assertEqual(queue_edits.ping_due(self.agent, datetime(2026, 11, 23, 19, 0)), [])
        self.assertEqual(self.agent.outbox.take(), [])

    def test_bare_done_with_no_ping_asks(self):
        self.assertIn("Done with what?", self.agent.handle("done").text)

    def test_timed_lines_read_everywhere(self):
        self.agent.handle("remind me at 5pm to read")
        self.assertIn("Read (due today 17:00, new today)", self.agent.handle("open").text)
        items = morning_brief.open_items(self.fx.brain)
        self.assertEqual(items[-1].due, date(2026, 11, 22))

    # --- C: a bare date after a reminder ---------------------------------------

    def test_a_bare_date_just_after_a_reminder_moves_it(self):
        self.clock.when = datetime(2026, 11, 18, 20, 32)
        reply = self.agent.handle("remind book a private room at Slurp Theory for dinner")
        self.assertIn("Send a day or a time now", reply.text)
        first = self.last_line()
        self.clock.when = datetime(2026, 11, 18, 20, 33)
        reply = self.agent.handle("Due date end of week")
        self.assertIn("Moved:", reply.text)
        self.assertIn("Fri 20 Nov", reply.text)
        self.assertTrue(self.last_line().endswith("| due: 2026-11-20"))
        self.assertIn("replaced by inbox/captures/2026-11-18-2033.md", self.queue())
        self.assertNotIn(first, checklist.open_lines(self.fx.brain))
        self.assertEqual(self.model.calls, [])

    def test_a_bare_date_later_is_sorted_as_usual(self):
        self.agent.handle("remind me to book Slurp Theory")
        self.clock.when += timedelta(minutes=11)
        self.model.will_say("capture")
        self.agent.handle("end of week")
        self.assertEqual(len(self.model.calls), 1)

    def test_a_sentence_with_a_date_is_not_a_follow_up(self):
        self.agent.handle("remind me to book Slurp Theory")
        self.model.will_say("capture")
        self.agent.handle("Gloria lands on friday")
        self.assertEqual(len(self.model.calls), 1)


class GuardTest(unittest.TestCase):
    def test_the_new_endings_pass_the_commit_check_and_nothing_else_does(self):
        day = date(2026, 11, 22)
        old = REQUESTS_HEADER + QUEUE
        for new in (
            old.replace(NONE_BOB, ticked(NONE_BOB, day, "dropped")),
            old.replace(LAURA, ticked(LAURA, day, "replaced", "inbox/captures/2026-11-22-1000.md")),
            old.replace(TASK, ticked(TASK, day, "replaced", "task added 2026-11-22 10:00")),
            old + "- [ ] 2026-11-22 10:00 | reminder | inbox/captures/2026-11-22-1000.md | due: 2026-11-22 17:00\n",
        ):
            self.assertEqual(only_appends_and_ticks(old, new), "")
        for new in (
            old.replace(NONE_BOB, ticked(NONE_BOB, day, "replaced", "inbox/captures/notes.md")),
            old.replace(NONE_BOB, NONE_BOB.replace("- [ ]", "- [x]") + " | done 2026-11-22 -> deleted"),
            old + "- [ ] 2026-11-22 10:00 | reminder | inbox/captures/x.md | due: 5pm\n",
        ):
            self.assertTrue(only_appends_and_ticks(old, new), new[-90:])


class DatesTest(unittest.TestCase):
    NOW = datetime(2026, 11, 18, 13, 48)  # a Wednesday

    def test_times(self):
        cases = {
            "remind me at 5pm to read": (date(2026, 11, 18), time(17, 0)),
            "at 9am": (date(2026, 11, 19), time(9, 0)),  # already past: tomorrow
            "call mom at 5:30 pm tomorrow": (date(2026, 11, 19), time(17, 30)),
            "at 5": (date(2026, 11, 18), time(17, 0)),
            "05:30 run": (date(2026, 11, 19), time(5, 30)),
            "tonight": (date(2026, 11, 18), time(20, 0)),
            "tomorrow morning": (date(2026, 11, 19), time(9, 0)),
            "in 2 hours": (date(2026, 11, 18), time(15, 48)),
            "in half an hour": (date(2026, 11, 18), time(14, 18)),
            "on the 30th at 3pm": (date(2026, 11, 30), time(15, 0)),
            "send the deck on Fri": (date(2026, 11, 20), None),
            "book Slurp Theory": (None, None),
            "version 1.10 is out": (None, None),
        }
        for text, expected in cases.items():
            self.assertEqual(find_due(text, self.NOW), expected, text)

    def test_due_field_round_trip(self):
        for day, at in ((None, None), (date(2026, 11, 18), None), (date(2026, 11, 18), time(17, 0))):
            self.assertEqual(parse_due_field(due_field(day, at)), (day, at) if day else (None, None))

    def test_bare_when(self):
        for text in ("Due date end of week", "fri 5pm", "make it tomorrow", "tomorrow at 9", "the 30th"):
            self.assertTrue(queue_edits.is_bare_when(text, self.NOW), text)
        for text in ("Gloria lands on friday", "book Slurp Theory", "remind me friday to call"):
            self.assertFalse(queue_edits.is_bare_when(text, self.NOW), text)



class VoiceDefaultTest(unittest.TestCase):
    """The agent ships plain: no config line is needed for English."""

    def test_the_default_voice_is_plain(self):
        from munshi import voice
        saved = os.environ.pop("MUNSHI_VOICE", None)
        self.addCleanup(lambda: saved is not None and os.environ.__setitem__("MUNSHI_VOICE", saved))
        v = voice.for_config(Config())
        self.assertTrue(v.plain)
        self.assertEqual(v.say("captured"), "Captured.")

    def test_the_example_config_says_plain(self):
        from pathlib import Path
        text = (Path(__file__).resolve().parent.parent / "config.example.ini").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^voice = plain$")


if __name__ == "__main__":
    unittest.main()
