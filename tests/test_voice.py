"""The voice: plain by default, and a persona's fixed lines read from agent/VOICE.md."""

import logging
import os
import random
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

from munshi import voice
from munshi.config import Config
from munshi.loop import MENU, Agent
from munshi.skills import morning_brief
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture
from tests.persona_fixture import LINES, PERSONA_MD, VOICE_MD
from tests.test_agent import FakeModel


class PlaceholderTest(unittest.TestCase):
    def test_names_are_collected(self):
        self.assertEqual(voice.placeholders("Reminder saved for {date}."), frozenset({"date"}))
        self.assertEqual(voice.placeholders("{count} open{new}"), frozenset({"count", "new"}))
        self.assertEqual(voice.placeholders("none here"), frozenset())
        self.assertEqual(voice.placeholders("{date} and {date}"), frozenset({"date"}))
        self.assertEqual(voice.placeholders("a literal {{brace}}"), frozenset())

    def test_anything_the_agent_will_not_fill_is_refused(self):
        for text in ("{0}", "{}", "{date.__class__}", "{date[0]}", "{date!r}", "{n:>5}", "{unclosed", "stray }"):
            self.assertIsNone(voice.placeholders(text), text)

    def test_every_plain_line_is_itself_a_valid_line(self):
        for key, text in voice.PLAIN.items():
            self.assertIsNotNone(voice.placeholders(text), key)


class ParseTest(unittest.TestCase):
    def test_the_fixture_persona_parses_whole(self):
        lines, problems = voice.parse_voice_file(VOICE_MD)
        self.assertEqual(problems, [])
        for key, wanted in LINES.items():
            self.assertEqual(lines[key], wanted, key)

    def test_a_line_may_leave_out_the_agents_own_name(self):
        lines, problems = voice.parse_voice_file("## unreachable\n- Dozed off. Try again in a minute.\n")
        self.assertEqual(lines, {"unreachable": ["Dozed off. Try again in a minute."]})
        self.assertEqual(problems, [])

    def test_a_line_with_other_placeholders_is_dropped(self):
        text = (
            "## reminder_dated\n- Logged for {date}.\n- Logged.\n- Logged for {day}.\n- Logged for {date} {date}x.\n"
            "- Logged for {date} at {time}.\n"
        )
        lines, problems = voice.parse_voice_file(text)
        self.assertEqual(lines, {"reminder_dated": ["Logged for {date}.", "Logged for {date} {date}x."]})
        self.assertEqual(len(problems), 3)
        self.assertTrue(all(p.startswith("reminder_dated: dropped a line whose placeholders") for p in problems))

    def test_a_line_that_names_nothing_for_a_plain_line_that_does_is_dropped(self):
        lines, problems = voice.parse_voice_file("## captured\n- Logged {date}.\n- Logged.\n")
        self.assertEqual(lines, {"captured": ["Logged."]})
        self.assertEqual(len(problems), 1)

    def test_a_line_with_a_placeholder_the_agent_cannot_fill_is_dropped(self):
        text = "## captured\n- {0}\n- {date.__class__}\n- {oops\n- Fine.\n"
        lines, problems = voice.parse_voice_file(text)
        self.assertEqual(lines, {"captured": ["Fine."]})
        self.assertEqual(len(problems), 3)
        self.assertTrue(all("cannot fill" in p for p in problems))

    def test_an_unknown_key_is_dropped_with_its_lines(self):
        text = "## captured\n- Logged.\n## made_up\n- Hello.\n- World.\n## resume\n- Back on course.\n"
        lines, problems = voice.parse_voice_file(text)
        self.assertEqual(lines, {"captured": ["Logged."], "resume": ["Back on course."]})
        self.assertEqual(problems, ["unknown key 'made_up' dropped"])

    def test_comments_prose_and_other_headings_are_ignored(self):
        text = (
            "# Title\n- not under a key\nSome prose.\n"
            "<!-- a comment\n## captured\n- hidden\n-->\n"
            "## captured\n<!-- plain: Captured. -->\n- Logged.\n### a smaller heading\n- Kept: only ## headings change the key\n"
            "-No space, not a bullet\n- \n* star, not a bullet\n"
        )
        lines, problems = voice.parse_voice_file(text)
        self.assertEqual(problems, [])
        self.assertEqual(lines, {"captured": ["Logged.", "Kept: only ## headings change the key"]})

    def test_a_key_may_be_split_over_two_headings(self):
        lines, _ = voice.parse_voice_file("## captured\n- A.\n## resume\n- B.\n## captured\n- C.\n")
        self.assertEqual(lines["captured"], ["A.", "C."])

    def test_a_key_with_no_usable_line_is_absent(self):
        lines, problems = voice.parse_voice_file("## reminder_dated\n- Nothing to see.\n")
        self.assertEqual(lines, {})
        self.assertEqual(len(problems), 1)

    def test_an_empty_plain_line_takes_lines_with_no_placeholders(self):
        self.assertEqual(voice.PLAIN["overdue_nudge"], "")
        lines, problems = voice.parse_voice_file("## overdue_nudge\n- Drifting.\n- Drifting {n}.\n")
        self.assertEqual(lines, {"overdue_nudge": ["Drifting."]})
        self.assertEqual(len(problems), 1)


class VoiceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.file = Path(self._tmp.name) / "VOICE.md"

    def persona(self, text=VOICE_MD, **kw):
        if text is not None:
            self.file.write_text(text, encoding="utf-8")
        return voice.Voice("persona", random.Random(kw.pop("seed", 1)), voice_file=self.file, **kw)

    def test_plain_says_the_plain_line_and_never_reads_the_file(self):
        v = voice.Voice("plain", voice_file=self.file)  # the file does not exist; no warning, no error
        for key, text in voice.PLAIN.items():
            if "{" not in text:
                self.assertEqual(v.say(key), text)
        self.assertEqual(v.say("reminder_dated", date="Fri 20 Nov"), "Reminder saved for Fri 20 Nov.")

    def test_persona_says_its_lines_and_fills_the_facts(self):
        v = self.persona()
        self.assertIn(v.say("captured"), LINES["captured"])
        said = v.say("reminder_dated", date="Fri 20 Nov")
        self.assertIn("Fri 20 Nov", said)
        self.assertIn(said.replace("Fri 20 Nov", "{date}"), LINES["reminder_dated"])
        self.assertEqual(v.say("evening_head", count=3, new=", 1 new today"), "Dusk watch. 3 open, 1 new today.")
        self.assertEqual(v.say("unreachable", agent="Bob"), "Bob is out of range. Try again in a minute.")

    def test_the_agents_name_fills_agent_without_being_passed(self):
        self.assertEqual(self.persona(agent_name="Bob").say("unreachable"), "Bob is out of range. Try again in a minute.")

    def test_never_the_same_line_twice_running(self):
        v = self.persona(seed=0)
        said = [v.say("captured") for _ in range(40)]
        self.assertTrue(all(a != b for a, b in zip(said, said[1:])))
        self.assertEqual(set(said), set(LINES["captured"]))

    def test_a_key_the_persona_does_not_have_is_plain(self):
        v = self.persona()
        self.assertEqual(v.say("resume"), voice.PLAIN["resume"])
        self.assertEqual(v.say("open_tail"), voice.PLAIN["open_tail"])  # commands stay as the program wrote them

    def test_a_missing_file_is_plain_with_one_warning(self):
        with self.assertLogs("munshi", "WARNING") as logged:
            v = voice.Voice("persona", voice_file=self.file)
            self.assertEqual(v.say("captured"), "Captured.")
            self.assertEqual(v.say("captured"), "Captured.")
        self.assertEqual(len([r for r in logged.records if "is missing" in r.getMessage()]), 1)

    def test_bad_lines_are_logged_and_the_rest_used(self):
        text = "## captured\n- Logged {date}.\n- Logged.\n## made_up\n- X.\n"
        with self.assertLogs("munshi", "WARNING") as logged:
            v = self.persona(text)
        messages = [r.getMessage() for r in logged.records]
        self.assertTrue(any("captured: dropped a line whose placeholders" in m for m in messages), messages)
        self.assertTrue(any("unknown key 'made_up' dropped" in m for m in messages), messages)
        self.assertEqual(v.say("captured"), "Logged.")

    def test_a_file_that_changes_is_read_again(self):
        v = self.persona("## captured\n- First.\n")
        self.assertEqual(v.say("captured"), "First.")
        self.file.write_text("## captured\n- Second, and longer.\n", encoding="utf-8")
        self.assertEqual(v.say("captured"), "Second, and longer.")
        self.file.unlink()
        with self.assertLogs("munshi", "WARNING"):
            self.assertEqual(v.say("captured"), "Captured.")

    def test_a_file_that_is_too_large_is_ignored(self):
        with mock.patch.object(voice, "MAX_VOICE_BYTES", 10), self.assertLogs("munshi", "WARNING") as logged:
            v = self.persona()
        self.assertTrue(any("ignored" in r.getMessage() for r in logged.records))
        self.assertEqual(v.say("captured"), "Captured.")

    def test_an_unreadable_file_is_plain(self):
        self.file.write_bytes(b"\xff\xfe## captured\n- x\n")
        with self.assertLogs("munshi", "WARNING"):
            v = voice.Voice("persona", voice_file=self.file)
        self.assertEqual(v.say("captured"), "Captured.")

    def test_an_unknown_voice_name_is_plain(self):
        self.assertTrue(voice.Voice("anything-else", voice_file=self.file).plain)
        with self.assertLogs("munshi", "WARNING"):  # no VOICE.md here
            self.assertFalse(voice.Voice("persona", voice_file=self.file).plain)


class SettingTest(unittest.TestCase):
    def setUp(self):
        self._old = dict(os.environ)
        os.environ.pop("MUNSHI_VOICE", None)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old)))

    def test_the_default_is_plain(self):
        self.assertEqual(Config().voice, "plain")
        self.assertTrue(voice.for_config(Config()).plain)

    def test_persona_switches_it_on(self):
        with self.assertLogs("munshi", "WARNING"):  # no VOICE.md in the default brain path
            v = voice.for_config(replace(Config(), voice="persona"))
        self.assertEqual(v.name, "persona")
        self.assertEqual(v.voice_file, Path("~/brain").expanduser() / "agent/VOICE.md")

    def test_the_environment_follows_the_same_rule(self):
        os.environ["MUNSHI_VOICE"] = " Persona "
        with self.assertLogs("munshi", "WARNING"):
            self.assertEqual(voice.for_config(Config()).name, "persona")
        os.environ["MUNSHI_VOICE"] = "plain"
        self.assertEqual(voice.for_config(replace(Config(), voice="persona")).name, "plain")

    def test_any_other_value_is_plain_and_the_log_says_so(self):
        for value in ("PERSONAS", "on", "true", "other-voice"):
            os.environ["MUNSHI_VOICE"] = value
            with self.assertLogs("munshi", "WARNING") as logged:
                self.assertTrue(voice.for_config(Config()).plain, value)
            self.assertIn("using plain", logged.output[0])
        os.environ.pop("MUNSHI_VOICE")
        with self.assertLogs("munshi", "WARNING"):
            self.assertTrue(voice.for_config(replace(Config(), voice="typo")).plain)

    def test_an_empty_environment_value_falls_back_to_the_config(self):
        os.environ["MUNSHI_VOICE"] = ""
        with self.assertLogs("munshi", "WARNING"):
            self.assertEqual(voice.for_config(replace(Config(), voice="persona")).name, "persona")


class AgentVoiceTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.fx.write("agent/PERSONA.md", PERSONA_MD)
        self.fx.write("agent/VOICE.md", VOICE_MD)
        self.model = FakeModel()
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir)
        self.now = datetime(2026, 11, 13, 7, 30)

    def agent(self, name):
        os.environ["MUNSHI_VOICE"] = name
        return Agent(self.cfg, chat=self.model, now=lambda: self.now)

    def test_the_persona_speaks_but_does_the_same_work(self):
        agent = self.agent("persona")
        reply = agent.handle("note the call went well")
        self.assertIn(reply.text.split(" 1 waiting")[0], LINES["captured"])
        self.assertTrue(reply.text.endswith("1 waiting."))
        queue = self.fx.read("agent/requests.md").splitlines()
        self.assertTrue(queue[-1].endswith("| due: -"))
        self.assertTrue(queue[-1].startswith("- [ ] 2026-11-13 07:30 | capture | inbox/captures/2026-11-13-0730"))

    def test_the_menu_is_in_her_words_but_the_commands_are_the_programs(self):
        agent = self.agent("persona")
        menu = agent.handle("hi").text
        self.assertNotEqual(menu, MENU)
        self.assertTrue(menu.startswith("Standing by. This is what I can do."))
        self.assertIn("done 1 3 - tick those off", menu)

    def test_a_reminder_keeps_its_date(self):
        reply = self.agent("persona").handle("remind me fri to call the bank")
        self.assertTrue(any(line.format(date="Fri 20 Nov") in reply.text for line in LINES["reminder_dated"]), reply.text)

    def test_the_plain_agent_ignores_a_voice_file_in_the_brain(self):
        agent = self.agent("plain")
        self.assertEqual(agent.handle("note the call went well").text, "Captured. 1 waiting.")
        self.assertEqual(agent.handle("hi").text, MENU)

    def test_persona_with_no_voice_file_is_plain(self):
        (self.fx.brain / "agent/VOICE.md").unlink()
        with self.assertLogs("munshi", "WARNING"):
            agent = self.agent("persona")
        self.assertEqual(agent.handle("note the call went well").text, "Captured. 1 waiting.")

    def test_the_brief_in_her_voice_carries_the_card_and_the_nudge(self):
        self.fx.write("agent/requests.md", REQUESTS_HEADER +
                      "- [ ] 2026-11-09 08:00 | reminder | inbox/captures/2026-11-09-0800.md | due: 2026-11-10\n")
        self.fx.write("inbox/captures/2026-11-09-0800.md", "---\nkind: reminder\n---\n\ncall the bank\n")
        text = morning_brief.run(self.agent("persona"), self.now, fetcher=lambda url, timeout=20: b"")
        self.assertEqual(text.split("\n")[0], "Good morning, crew. Fri 13 Nov")
        self.assertIn("Some jobs are drifting.", text)
        opener_prompt = self.model.calls[0]["messages"][-1]["content"]
        self.assertIn("You are Skipper, who captains a small ferry.", opener_prompt)
        self.assertIn("Never write or quote poetry.", opener_prompt)

    def test_the_plain_brief_has_no_card(self):
        text = morning_brief.run(self.agent("plain"), self.now, fetcher=lambda url, timeout=20: b"")
        self.assertTrue(text.startswith("Morning brief, Fri 13 Nov"))
        self.assertNotIn("Skipper", self.model.calls[0]["messages"][-1]["content"])

    def test_a_voice_file_synced_in_later_is_picked_up_without_a_restart(self):
        agent = self.agent("persona")
        self.assertIn(agent.handle("note one").text.split(" 1 waiting")[0], LINES["captured"])
        self.fx.write("agent/VOICE.md", "## captured\n- Different now.\n")
        self.assertEqual(agent.handle("note two").text, "Different now. 2 waiting.")


if __name__ == "__main__":
    unittest.main()
