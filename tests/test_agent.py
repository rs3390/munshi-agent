"""The agent's loop with tools: code acts, the model sorts and writes."""

import json
import os
import unittest
from dataclasses import replace
from datetime import datetime

from munshi import llm
from munshi.config import Config
from munshi.dates import find_due_date
from munshi.loop import EMPTY_MESSAGE, NOT_FOUND, PAUSED, REFUSED, Agent, split_prefix
from munshi.search import search
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture, git

NOW = datetime(2026, 11, 11, 9, 14)  # a Wednesday
STATS = {"total_s": 2.0, "load_s": 0.0, "read_tokens": 500, "read_s": 1.0, "read_rate": 500.0,
         "wrote_tokens": 8, "wrote_s": 1.0, "wrote_rate": 8.0}


class FakeModel:
    """Stands in for the model. Sorting requests get the next queued label."""

    def __init__(self):
        self.calls = []
        self.labels = []
        self.answer = "Sell the boring step."

    def __call__(self, host, model, messages, **kwargs):
        self.calls.append({"model": model, "messages": messages, **kwargs})
        if kwargs.get("output_schema"):
            text = self.labels.pop(0) if self.labels else '{"label": "queue", "due": ""}'
            return llm.Reply(text=text, model=model, stats=dict(STATS))
        if kwargs.get("on_token"):
            kwargs["on_token"](self.answer)
        return llm.Reply(text=self.answer, model=model, stats=dict(STATS))

    def will_say(self, label, due=""):
        self.labels.append(json.dumps({"label": label, "due": due}))


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))

        self.model = FakeModel()
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir)
        self.agent = Agent(self.cfg, chat=self.model, now=lambda: NOW)

    def queue(self):
        return self.fx.read("agent/requests.md")[len(REQUESTS_HEADER):]

    # --- prefixes handled in code, with no model call ----------------------

    def test_prefixes_and_commands_are_split_in_code(self):
        self.assertEqual(split_prefix("note: crews lose a day"), ("note", "crews lose a day"))
        self.assertEqual(split_prefix("Remind me on Friday"), ("remind", "me on Friday"))
        self.assertEqual(split_prefix("notes on the Anthropic note"), ("agent", "notes on the Anthropic note"))
        self.assertEqual(split_prefix("reminder for Friday"), ("agent", "reminder for Friday"))
        self.assertEqual(split_prefix(" STATUS "), ("status", ""))
        self.assertEqual(split_prefix("stop the presses"), ("agent", "stop the presses"))

    def test_note_is_captured_without_the_model_and_text_stays_off_github(self):
        reply = self.agent.handle("note: the ops lead said crews lose a day a week")
        self.assertEqual(reply.text, "Captured. 1 waiting.")
        self.assertEqual(self.model.calls, [])

        capture = self.fx.read("inbox/captures/2026-11-11-0914.md")
        self.assertIn("the ops lead said crews lose a day a week", capture)
        self.assertIn("kind: capture", capture)
        self.assertEqual(
            self.queue(), "- [ ] 2026-11-11 09:14 | capture | inbox/captures/2026-11-11-0914.md | due: -\n"
        )

        pushed = self.fx.remote_file("agent", "agent/requests.md")
        self.assertIn("inbox/captures/2026-11-11-0914.md", pushed)
        self.assertNotIn("ops lead", pushed)
        tracked = git(self.fx.remote, "ls-tree", "-r", "--name-only", "agent")
        self.assertNotIn("inbox", tracked)
        self.assertEqual(self.fx.remote_file("main", "agent/requests.md"), REQUESTS_HEADER)

    def test_remind_prefix_gets_its_date_from_code(self):
        reply = self.agent.handle("remind me to email the registrar tomorrow")
        self.assertEqual(reply.text, "Reminder saved for Thu 12 Nov. 1 waiting.")
        self.assertEqual(self.model.calls, [])
        self.assertIn("| reminder | inbox/captures/2026-11-11-0914.md | due: 2026-11-12", self.queue())
        self.assertIn("email the registrar tomorrow", self.fx.read("inbox/captures/2026-11-11-0914.md"))

    def test_private_text_is_kept_on_the_pi_and_never_sent_to_the_model(self):
        reply = self.agent.handle("private: draft a note to my landlord about the deposit")
        self.assertEqual(reply.text, "Saved privately. The text stays on the Pi. 1 waiting.")
        self.assertEqual(self.model.calls, [])
        self.assertIn("| private | inbox/captures/2026-11-11-0914.md | due: -", self.queue())
        self.assertNotIn("landlord", self.fx.remote_file("agent", "agent/requests.md"))
        self.assertIn("landlord", self.fx.read("inbox/captures/2026-11-11-0914.md"))

    def test_two_captures_in_one_minute_get_separate_files(self):
        self.agent.handle("note first")
        self.agent.handle("note second")
        self.assertIn("first", self.fx.read("inbox/captures/2026-11-11-0914.md"))
        self.assertIn("second", self.fx.read("inbox/captures/2026-11-11-0914-2.md"))
        self.assertEqual(len(self.queue().splitlines()), 2)

    def test_raw_and_think_go_straight_to_a_model_and_save_nothing(self):
        self.agent.handle("raw what is the capital of France?")
        self.agent.handle("think which day is best?")
        raw, think = self.model.calls
        self.assertEqual(raw["messages"], [{"role": "user", "content": "what is the capital of France?"}])
        self.assertEqual(raw["model"], "qwen3:4b-instruct")
        self.assertEqual(think["model"], "qwen3:4b")
        self.assertIs(think["think"], True)
        self.assertEqual(think["messages"], [{"role": "user", "content": "which day is best?"}])
        self.assertEqual(self.queue(), "")

    def test_empty_messages_do_nothing(self):
        for text in ["", "   ", "raw", "note:", "private"]:
            self.assertEqual(self.agent.handle(text).text, EMPTY_MESSAGE)
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.queue(), "")

    # --- sorted by the model, carried out by code ---------------------------

    def test_sorting_request_is_constrained_and_shares_the_fixed_opening(self):
        self.model.will_say("queue")
        self.agent.handle("draft a thank-you note to my professor")
        call = self.model.calls[0]
        self.assertEqual(call["messages"][0], {"role": "system", "content": "# Agent instructions (Pi)\n\nYou are Bob."})
        self.assertIn("Today is Wednesday 2026-11-11.", call["messages"][1]["content"])
        self.assertIn("Message: draft a thank-you note to my professor", call["messages"][1]["content"])
        self.assertEqual(call["output_schema"]["properties"]["label"]["enum"],
                         ["capture", "reminder", "lookup", "queue", "refuse"])
        self.assertEqual(call["options"]["temperature"], 0)

    def test_queue_label_writes_a_task_line_and_pushes(self):
        self.model.will_say("queue")
        reply = self.agent.handle("draft a thank-you note to my professor")
        self.assertEqual(reply.text, "Queued for a session. 1 waiting.")
        self.assertEqual(reply.label, "queue")
        line = "- [ ] 2026-11-11 09:14 | task | draft a thank-you note to my professor | due: -\n"
        self.assertEqual(self.queue(), line)
        self.assertEqual(self.fx.remote_file("agent", "agent/requests.md"), REQUESTS_HEADER + line)
        self.assertEqual(len(self.model.calls), 1)  # sorted only; the model wrote no reply

    def test_capture_label_saves_a_capture(self):
        self.model.will_say("capture")
        reply = self.agent.handle("the registrar said forms are due in January")
        self.assertEqual(reply.text, "Captured. 1 waiting.")
        self.assertIn("| capture | inbox/captures/", self.queue())

    def test_reminder_label_prefers_the_date_found_by_code(self):
        self.model.will_say("reminder", due="2026-11-30")  # the model's arithmetic is wrong
        reply = self.agent.handle("please ping me about the visa on Friday")
        self.assertEqual(reply.text, "Reminder saved for Fri 13 Nov. 1 waiting.")
        self.assertIn("due: 2026-11-13", self.queue())

    def test_reminder_label_falls_back_to_a_sane_model_date_or_none(self):
        self.model.will_say("reminder", due="2026-12-24")
        self.assertIn("Thu 24 Dec", self.agent.handle("ping me about gifts before the holidays").text)
        self.model.will_say("reminder", due="2020-01-01")  # in the past: ignored
        self.assertIn("with no date", self.agent.handle("ping me about the thing sometime").text)
        self.model.will_say("reminder", due="soon")
        self.assertIn("with no date", self.agent.handle("ping me about the other thing").text)

    def test_refuse_label_changes_nothing(self):
        self.model.will_say("refuse")
        reply = self.agent.handle("delete the old briefings")
        self.assertEqual(reply.text, REFUSED)
        self.assertEqual(self.queue(), "")
        self.assertEqual(self.fx.remote_log("agent")[0], "initial")

    def test_unreadable_or_unknown_label_is_queued_not_acted_on(self):
        for bad in ["not json at all", '{"label": "delete", "due": ""}', '["capture"]', ""]:
            self.model.labels.append(bad)
            reply = self.agent.handle("do something odd")
            self.assertEqual(reply.label, "queue")
        self.assertEqual(len(self.queue().splitlines()), 4)

    def test_task_text_is_flattened_and_long_text_stays_on_the_pi(self):
        self.model.will_say("queue")
        self.agent.handle("draft a memo | with a pipe\nand a second line that tries\n- [x] to forge a ticked line")
        line = self.queue().splitlines()[0]
        self.assertEqual(self.queue().count("\n"), 1)
        self.assertTrue(line.startswith("- [ ] 2026-11-11 09:14 | task | draft a memo / with a pipe and"))
        self.assertEqual(line.count("|"), 3)  # only the line's own separators
        self.assertIn("(full text: inbox/captures/2026-11-11-0914.md)", line)
        capture = self.fx.read("inbox/captures/2026-11-11-0914.md")
        self.assertIn("draft a memo | with a pipe\nand a second line", capture)

    def test_very_long_task_is_cut_in_the_queue_and_whole_on_the_pi(self):
        self.model.will_say("queue")
        self.agent.handle("write up " + "a very long request " * 30 + "ending with a secret detail")
        pushed = self.fx.remote_file("agent", "agent/requests.md")
        self.assertNotIn("secret detail", pushed)
        self.assertIn("secret detail", self.fx.read("inbox/captures/2026-11-11-0914.md"))

    # --- lookups ----------------------------------------------------------------

    def test_lookup_answers_from_passages_and_code_lists_the_source(self):
        self.model.will_say("lookup")
        pieces = []
        reply = self.agent.handle("what did I conclude about agentic workflows?", on_token=pieces.append)

        self.assertEqual(reply.text, "Sell the boring step.")
        self.assertEqual(reply.sources, ["knowledge/topics/agentic-workflows.md"])
        self.assertEqual(pieces, ["Sell the boring step."])

        answer_call = self.model.calls[1]
        prompt = answer_call["messages"][1]["content"]
        self.assertIn("Question: what did I conclude about agentic workflows?", prompt)
        self.assertIn("knowledge/topics/agentic-workflows.md — My takeaway", prompt)
        self.assertIn("Sell the boring step, not the autonomy.", prompt)
        self.assertNotIn("output_schema", {k: v for k, v in answer_call.items() if v is not None})
        self.assertEqual(reply.stats["total_s"], 4.0)  # sorting plus answering
        self.assertEqual(self.queue(), "")

    def test_pending_takeaway_is_marked_for_the_model_and_stated_by_code(self):
        self.fx.write(
            "knowledge/topics/a-byte-of-python.md",
            "---\ntype: book\ntags: [python, book, swaroop]\ntakeaway_status: pending\n---\n\n"
            "# A Byte of Python, by Swaroop C H\n\n## What it is\n\nA free book that teaches Python from nothing.\n\n"
            "## My takeaway\n\n"
            "- What would our onboarding look like if every screen ended with something that runs?\n"
            "- Which three ideas does a plant manager need, and in what order?\n",
        )
        self.model.will_say("lookup")
        self.model.answer = "You concluded that every screen should end with something that runs."  # the model slips
        reply = self.agent.handle("what did I conclude from A Byte of Python?")

        prompt = self.model.calls[1]["messages"][1]["content"]
        self.assertIn("the founder has NOT written this takeaway yet", prompt)
        self.assertIn("never turn a question or a prompt in the notes into a conclusion", prompt)
        self.assertEqual(
            reply.notes,
            ["Your takeaway in knowledge/topics/a-byte-of-python.md is still pending. "
             "It holds prompts, not conclusions."],
        )
        self.assertEqual(self.model.calls[1]["options"]["num_predict"], 120)

    def test_source_lines_written_by_the_model_are_dropped(self):
        self.model.will_say("lookup")
        self.model.answer = "Sell the boring step.  \n\nSource: knowledge/topics/made-up.md\nSources: x.md"
        reply = self.agent.handle("what did I conclude about agentic workflows?")
        self.assertEqual(reply.text, "Sell the boring step.")
        self.assertEqual(reply.sources, ["knowledge/topics/agentic-workflows.md"])
        self.assertIn("Do not name files or add a source line", self.model.calls[1]["messages"][1]["content"])

    def test_completed_takeaway_carries_no_pending_note(self):
        self.model.will_say("lookup")
        reply = self.agent.handle("what did I conclude about agentic workflows?")
        self.assertEqual(reply.notes, [])
        self.assertNotIn("NOT written", self.model.calls[1]["messages"][1]["content"])

    def test_frontmatter_is_never_handed_over_as_a_passage(self):
        found = search(self.fx.brain, "workflow-secret-tag agents")
        self.assertTrue(all("takeaway_status" not in p.text and "workflow-secret-tag" not in p.text for p in found))

    def test_not_in_the_brain_comes_from_code_with_no_second_model_call(self):
        self.model.will_say("lookup")
        reply = self.agent.handle("what do my notes say about zeppelins?")
        self.assertEqual(reply.text, NOT_FOUND)
        self.assertEqual(len(self.model.calls), 1)

    def test_section_whose_heading_names_the_topic_ranks_first(self):
        self.fx.write(
            "outputs/briefings/2026-10-18-weekly.md",
            "# Weekly\n\n## Risks\n\nThe milestone is at risk. The milestone may slip. Validation is thin; "
            "validation needs interviews; the milestone matters.\n",
        )
        self.fx.write(
            "startup/context.md",
            "# Context\n\n## Next validation milestones\n\nFifteen expert interviews by the end of the month.\n",
        )
        found = search(self.fx.brain, "what is my validation milestone?")
        self.assertEqual((found[0].path, found[0].heading), ("startup/context.md", "Next validation milestones"))

    def test_search_skips_raw_intake_and_the_agents_own_files(self):
        self.fx.write("inbox/captures/2026-11-10-0800.md", "zeppelin hangar visit notes")
        self.fx.write("agent/notes.md", "zeppelin plans for the agent")
        self.fx.write("tmp/scratch.md", "zeppelin scratch")
        self.assertEqual(search(self.fx.brain, "zeppelin"), [])
        self.fx.write("knowledge/notes-and-takeaways/airships.md", "# Airships\n\nThe zeppelin era ended in 1937.\n")
        found = search(self.fx.brain, "zeppelin")
        self.assertEqual([p.path for p in found], ["knowledge/notes-and-takeaways/airships.md"])

    # --- stop, resume, status, failures ---------------------------------------

    def test_stop_blocks_every_write_until_resume(self):
        self.assertIn("Paused", self.agent.handle("stop").text)
        self.model.will_say("queue")
        self.assertEqual(self.agent.handle("note something").text, PAUSED)
        self.assertEqual(self.agent.handle("private something").text, PAUSED)
        self.assertEqual(self.agent.handle("draft a memo").text, PAUSED)
        self.assertEqual(self.agent.handle("sync").text, PAUSED)
        self.assertEqual(self.queue(), "")
        self.assertFalse((self.fx.brain / "inbox").exists())

        # A new run of the program is still paused.
        again = Agent(self.cfg, chat=self.model, now=lambda: NOW)
        self.assertEqual(again.handle("note something").text, PAUSED)

        self.model.will_say("lookup")
        self.assertEqual(again.handle("what did I conclude about agentic workflows?").label, "lookup")

        self.assertEqual(again.handle("resume").text, "Resumed.")
        self.assertEqual(again.handle("note something").text, "Captured. 1 waiting.")

    def test_status_reports_queue_branch_and_last_push(self):
        self.agent.handle("note one")
        text = self.agent.handle("status").text
        self.assertIn("1 waiting in the queue.", text)
        self.assertIn("Branch: agent.", text)
        self.assertIn("Last push: 2026-11-11 09:14.", text)
        self.assertIn("Running.", text)

    def test_failed_push_keeps_the_work_and_says_so(self):
        git(self.fx.brain, "remote", "set-url", "origin", str(self.fx.brain.parent / "gone.git"))
        reply = self.agent.handle("note saved while offline")
        self.assertEqual(reply.text, "Captured. 1 waiting. Saved on the Pi; not yet pushed to GitHub.")
        self.assertEqual(git(self.fx.brain, "log", "--format=%s", "-1").strip(), "Bob: queue +1 (capture)")
        self.assertIn("Last sync problem", self.agent.handle("status").text)

    def test_wrong_branch_saves_nothing_to_the_queue(self):
        git(self.fx.brain, "checkout", "-q", "main")
        reply = self.agent.handle("note written on the wrong branch")
        self.assertIn("Not saved.", reply.text)
        self.assertIn("only writes on 'agent'", reply.text)
        self.assertEqual(self.queue(), "")
        self.assertEqual(self.fx.remote_file("main", "agent/requests.md"), REQUESTS_HEADER)

    def test_sync_brings_in_a_new_rulebook_from_main(self):
        git(self.fx.brain, "checkout", "-q", "main")
        self.fx.write("agent/AGENT_INSTRUCTIONS.md", "# Agent instructions (Pi)\n\nNew rules.\n")
        git(self.fx.brain, "commit", "-q", "-am", "founder edits the rulebook")
        git(self.fx.brain, "push", "-q", "origin", "main")
        git(self.fx.brain, "checkout", "-q", "agent")

        self.model.will_say("queue")
        self.agent.handle("first, with the old rulebook")
        self.assertIn("You are Bob.", self.model.calls[-1]["messages"][0]["content"])

        self.assertEqual(self.agent.handle("sync").text, "Synced with main.")
        self.model.will_say("queue")
        self.agent.handle("second, with the new rulebook")
        self.assertIn("New rules.", self.model.calls[-1]["messages"][0]["content"])
        self.assertIn("first, with the old rulebook", self.fx.remote_file("agent", "agent/requests.md"))
        self.assertEqual(self.fx.remote_file("main", "agent/requests.md"), REQUESTS_HEADER)


class DatesTest(unittest.TestCase):
    def test_common_ways_of_naming_a_day(self):
        today = NOW.date()  # Wednesday 11 November 2026
        cases = {
            "email the registrar tomorrow": "2026-11-12",
            "call him today": "2026-11-11",
            "on Friday": "2026-11-13",
            "next Wednesday": "2026-11-18",
            "Wednesday": "2026-11-18",
            "in 3 days": "2026-11-14",
            "in 2 weeks": "2026-11-25",
            "next week": "2026-11-18",
            "on 14 Nov": "2026-11-14",
            "November 3rd": "2027-11-03",
            "by 2026-12-01": "2026-12-01",
            "the day after tomorrow": "2026-11-13",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(str(find_due_date(text, today)), expected)
        for text in ["no date here", "Feb 30", "may I ask a question", "2026-13-45"]:
            with self.subTest(text=text):
                self.assertIsNone(find_due_date(text, today))


if __name__ == "__main__":
    unittest.main()
