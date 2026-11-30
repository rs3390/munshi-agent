"""Promise offers: a note is read later, the offer comes from the outbox, yes sets it."""

import json
import os
import unittest
from dataclasses import replace
from datetime import datetime

from munshi import llm, offers
from munshi.config import Config
from munshi.loop import Agent, split_prefix
from tests.helpers import GIT_ENV, REQUESTS_HEADER, BrainFixture
from tests.test_promises import SET

NOW = datetime(2026, 11, 16, 9, 0)  # a Monday


class FakeReader:
    """Answers promise forms with queued replies; anything else is a plain reply."""

    def __init__(self):
        self.calls = []
        self.forms = []

    def __call__(self, host, model, messages, **kwargs):
        self.calls.append({"model": model, "messages": messages, **kwargs})
        if kwargs.get("output_schema"):
            text = self.forms.pop(0) if self.forms else '{"promises": []}'
            return llm.Reply(text=text, model=model, stats={"total_s": 1.0})
        return llm.Reply(text="ok", model=model, stats={})

    def will_find(self, *promises):
        self.forms.append(json.dumps({"promises": [
            {"kind": k, "person": who, "what": what, "when": when, "conditional": cond}
            for k, who, what, when, cond in promises
        ]}))


class OffersTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.model = FakeReader()
        # Setup A needs no worked notes, so no eval file in the fixture brain.
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir,
                           promise_setup="A", voice="plain")
        self.agent = Agent(self.cfg, chat=self.model, now=lambda: NOW)

    def queue(self):
        return self.fx.read("agent/requests.md")[len(REQUESTS_HEADER):]

    def test_answers_are_split_in_code(self):
        self.assertEqual(offers.parse_answer("yes"), ("yes", []))
        self.assertEqual(offers.parse_answer("Yes 1 3"), ("yes", [1, 3]))
        self.assertEqual(offers.parse_answer("haan 2"), ("yes", [2]))
        self.assertEqual(offers.parse_answer("no"), ("no", []))
        self.assertIsNone(offers.parse_answer("yes I spoke to justin"))
        self.assertIsNone(offers.parse_answer("no meeting today"))
        self.assertEqual(split_prefix("yes 2")[0], "yes")
        self.assertEqual(split_prefix("no")[0], "no")
        self.assertEqual(split_prefix("no meeting today")[0], "agent")

    def test_note_reply_is_instant_and_offer_comes_later(self):
        reply = self.agent.handle("note: told justin i'd send the deck fri")
        self.assertEqual(reply.text, "Captured. 1 waiting.")
        self.assertEqual(self.model.calls, [])  # nothing read yet

        self.model.will_find(("mine", "Justin", "send the deck", "fri", False))
        self.assertEqual(offers.process(self.agent, NOW), 1)
        [message] = self.agent.outbox.take()
        self.assertEqual(message, "From your note:\n1. Remind you on Fri 20 Nov: send the deck?\n\n"
                                  "Reply yes to set it, or no.")
        self.assertEqual(offers.process(self.agent, NOW), 0)  # the queue was taken

    def test_yes_sets_a_reminder_through_the_guard(self):
        self.agent.handle("note: deck to justin fri; lauren to send memo by thu")
        self.model.will_find(("mine", "Justin", "send the deck", "fri", False),
                             ("owed", "Lauren", "the memo", "by thu", False))
        offers.process(self.agent, NOW)
        message = self.agent.outbox.take()[0]
        self.assertIn("2. Check with you on Fri 20 Nov whether Lauren came through?", message)
        self.assertIn("yes 1 to pick", message)

        reply = self.agent.handle("yes 2")
        self.assertIn("Reminders set:\n- Fri 20 Nov: check whether Lauren came through: the memo", reply.text)
        self.assertIn("| reminder | inbox/captures/", self.queue())
        self.assertIn("due: 2026-11-20", self.queue())
        self.assertIn("check whether Lauren came through", self.fx.read(
            self.queue().splitlines()[-1].split(" | ")[2]))

        reply = self.agent.handle("yes")  # the one still waiting
        self.assertIn("send the deck (for Justin)", reply.text)
        self.assertEqual(self.agent.handle("yes").text, "Nothing waiting for a yes.")

    def test_no_drops_and_undated_offers_ask_for_a_day(self):
        self.agent.handle("note: renew the gym membership")
        self.model.will_find(("mine", "me", "renew the gym membership", "", False))
        offers.process(self.agent, NOW)
        message = self.agent.outbox.take()[0]
        self.assertIn("When should I remind you: renew the gym membership? Send remind and the day", message)
        self.assertNotIn("Reply yes", message)
        self.assertIn("has no day", self.agent.handle("yes 1").text)
        self.assertEqual(self.agent.handle("no").text, "Dropped. Nothing set.")

    def test_no_promise_no_message_and_off_means_off(self):
        self.agent.handle("note: the ops lead said crews lose a day a week")
        self.assertEqual(offers.process(self.agent, NOW), 0)
        self.assertEqual(self.agent.outbox.take(), [])

        off = Agent(replace(self.cfg, promise_setup="off"), chat=self.model, now=lambda: NOW)
        off.handle("note: deck to justin fri")
        self.model.will_find(("mine", "Justin", "send the deck", "fri", False))
        self.assertEqual(offers.process(off, NOW), 0)
        self.assertEqual(len(self.model.forms), 1)  # never asked

    def test_private_and_reminders_are_not_read(self):
        self.agent.handle("private: owe ravi a reply fri")
        self.agent.handle("remind me fri to send the deck")
        self.assertEqual(self.agent.state.get(offers.QUEUE_KEY, []), [])

    def test_a_mismatched_example_is_dropped_with_a_warning(self):
        # 2026-11-29: a brain whose c01 is "deck to sam fri" must not be shown "Justin" as its answer.
        self.fx.write("agent/evals/commitments.md", SET.replace(
            "| c01 | tune | clear | claude | deck to justin fri |", "| c01 | tune | clear | claude | deck to sam fri |"))
        agent = Agent(replace(self.cfg, promise_setup="B3"), chat=self.model, now=lambda: NOW)
        agent.handle("note: ravi model thu")
        self.model.will_find(("mine", "Ravi", "the model", "thu", False))
        with self.assertLogs("munshi", "WARNING") as logs:
            offers.process(agent, NOW)
        self.assertTrue(any("c01" in line and "Justin" in line for line in logs.output))
        forms = [c for c in self.model.calls if c.get("output_schema")]
        shown = " ".join(m["content"] for m in forms[-1]["messages"])
        self.assertNotIn("deck to sam fri", shown)
        self.assertIn("lauren to send memo by eod", shown)
        self.assertIn("Remind you", agent.outbox.take()[0])

    def test_setup_d_without_the_eval_file_offers_nothing(self):
        agent = Agent(replace(self.cfg, promise_setup="D"), chat=self.model, now=lambda: NOW)
        agent.handle("note: ravi model thu")
        self.assertEqual(offers.process(agent, NOW), 0)

    def test_setup_d_reads_three_times_and_votes(self):
        self.fx.write("agent/evals/commitments.md", SET)
        agent = Agent(replace(self.cfg, promise_setup="D"), chat=self.model, now=lambda: NOW)

        agent.handle("note: deck to justin fri")
        for _ in range(2):
            self.model.will_find(("mine", "Justin", "send the deck", "fri", False))
        self.model.will_find()
        offers.process(agent, NOW)
        forms = [c for c in self.model.calls if c.get("output_schema")]
        self.assertEqual(len(forms), 3)
        self.assertEqual(forms[0]["options"]["temperature"], 0.7)
        self.assertGreater(len(forms[0]["messages"]), 20)  # B3's worked notes are in the opening
        self.assertIn("Remind you on Fri 20 Nov", agent.outbox.take()[0])

        agent.handle("note: ravi model thu")
        self.model.will_find(("mine", "Ravi", "the model", "thu", False))
        self.model.will_find(("owed", "Ravi", "the model", "thu", False))
        self.model.will_find()
        offers.process(agent, NOW)
        message = agent.outbox.take()[0]
        self.assertIn("I read that note two ways", message)
        self.assertNotIn("Reply yes", message)


if __name__ == "__main__":
    unittest.main()
