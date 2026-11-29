"""Lookups through the brain's own search script, with the built-in search as fallback."""

import json
import os
import unittest
from dataclasses import replace

from munshi import llm
from munshi.config import Config
from munshi.loop import NOT_FOUND, Agent
from tests.helpers import GIT_ENV, BrainFixture
from tests.test_agent import NOW, STATS, FakeModel

# Stands in for the brain's scripts/search.py: records its arguments, returns fixed results.
FAKE_SCRIPT = '''import json, os, sys
open(os.environ["FAKE_SEARCH_LOG"], "w").write(json.dumps(sys.argv[1:]))
mode = os.environ.get("FAKE_SEARCH_MODE", "ok")
if mode == "fail":
    sys.exit(3)
if mode == "leak":
    print(json.dumps({"results": [
        {"path": "inbox/captures/2026-11-21-1015.md", "text": "a raw capture"},
        {"path": "identity/raj.md", "text": "who Raj is"},
        {"path": "../outside.md", "text": "outside the brain"}]}))
    sys.exit(0)
results = [] if mode == "empty" else [{
    "path": "knowledge/topics/a-byte-of-python.md", "heading": "A Byte of Python, by Swaroop C H > What it is",
    "text": "A free book that teaches Python from nothing.", "score": 0.03, "takeaway_status": "pending",
    "pending_takeaway": False}]
print(json.dumps({"results": results}))
'''


class RewritingModel(FakeModel):
    """Answers a rewrite request with keywords, or fails it on demand."""

    def __init__(self, fail_rewrite=False):
        super().__init__()
        self.fail_rewrite = fail_rewrite

    def __call__(self, host, model, messages, **kwargs):
        if "Turn the question into a search query" in messages[-1]["content"]:
            self.calls.append({"model": model, "messages": messages, **kwargs})
            if self.fail_rewrite:
                raise llm.ModelError("down")
            return llm.Reply(text="A Byte of Python  Swaroop", model=model, stats=dict(STATS))
        return super().__call__(host, model, messages, **kwargs)


class BrainSearchTest(unittest.TestCase):
    def setUp(self):
        self.fx = BrainFixture()
        self.addCleanup(self.fx.cleanup)
        self._old_env = dict(os.environ)
        os.environ.update(GIT_ENV)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._old_env)))
        self.fx.write("scripts/search.py", FAKE_SCRIPT)
        self.log = self.fx.state_dir.parent / "search-args.json"
        os.environ["FAKE_SEARCH_LOG"] = str(self.log)
        self.cfg = replace(Config(), brain_path=self.fx.brain, state_dir=self.fx.state_dir,
                           search_python=self.fx.brain / "no-such-python")
        self.model = RewritingModel()

    def agent(self, **changes):
        return Agent(replace(self.cfg, **changes), chat=self.model, now=lambda: NOW)

    def args(self):
        return json.loads(self.log.read_text())

    def test_lookup_rewrites_then_searches_the_index(self):
        self.model.will_say("lookup")
        reply = self.agent().handle("what did I make of the python book?")
        self.assertEqual(reply.sources, ["knowledge/topics/a-byte-of-python.md"])
        args = self.args()
        self.assertEqual(args[0], "what did I make of the python book? A Byte of Python Swaroop")
        self.assertEqual(args[args.index("--rare-from") + 1], "what did I make of the python book?")
        self.assertIn("agent/", args)
        # Sort, rewrite, answer; the rewrite reuses the rulebook already read.
        self.assertEqual(len(self.model.calls), 3)
        self.assertEqual(self.model.calls[1]["messages"][0], self.model.calls[2]["messages"][0])

    def test_pending_takeaway_is_stated_for_the_whole_note(self):
        self.model.will_say("lookup")
        reply = self.agent().handle("what did I conclude on byte of python?")
        self.assertEqual(len(reply.notes), 1)
        self.assertIn("still pending", reply.notes[0])

    def test_every_passage_of_a_pending_note_is_marked(self):
        self.model.will_say("lookup")
        self.agent().handle("what did I conclude on byte of python?")
        answer = self.model.calls[-1]["messages"][1]["content"]
        self.assertIn("has NOT written his takeaway on this note yet", answer)

    def test_find_prefix_looks_up_without_sorting(self):
        reply = self.agent().handle("find the python book")
        self.assertEqual(reply.label, "lookup")
        self.assertEqual(reply.sources, ["knowledge/topics/a-byte-of-python.md"])
        self.assertFalse(any(c.get("output_schema") for c in self.model.calls))  # no sorting call
        self.assertEqual(self.args()[self.args().index("--rare-from") + 1], "the python book")

    def test_failed_rewrite_still_searches_with_the_question(self):
        self.model = RewritingModel(fail_rewrite=True)
        self.model.will_say("lookup")
        reply = self.agent().handle("what did I conclude on byte of python?")
        self.assertEqual(self.args()[0], "what did I conclude on byte of python?")
        self.assertEqual(reply.sources, ["knowledge/topics/a-byte-of-python.md"])

    def test_rewrite_can_be_turned_off(self):
        self.model.will_say("lookup")
        self.agent(search_rewrite=False).handle("what did I conclude on byte of python?")
        self.assertEqual(self.args()[0], "what did I conclude on byte of python?")
        self.assertEqual(len(self.model.calls), 2)

    def test_failing_script_falls_back_to_the_builtin_search(self):
        os.environ["FAKE_SEARCH_MODE"] = "fail"
        self.model.will_say("lookup")
        reply = self.agent().handle("what did I conclude about agentic workflows?")
        self.assertEqual(reply.sources, ["knowledge/topics/agentic-workflows.md"])

    def test_a_script_that_returns_private_folders_is_not_believed(self):
        # Found by an outside review, 2026-11-28: returned paths were accepted unchecked.
        os.environ["FAKE_SEARCH_MODE"] = "leak"
        self.addCleanup(os.environ.pop, "FAKE_SEARCH_MODE", None)
        reply = self.agent().handle("find who is raj")
        self.assertNotIn("raw capture", reply.text)
        for source in reply.sources:
            self.assertFalse(source.startswith(("inbox/", "identity/", "..")), source)

    def test_no_results_is_not_in_the_brain(self):
        os.environ["FAKE_SEARCH_MODE"] = "empty"
        self.model.will_say("lookup")
        self.assertEqual(self.agent().handle("what do my notes say about zeppelins?").text, NOT_FOUND)


if __name__ == "__main__":
    unittest.main()


class RewriteCleanTest(unittest.TestCase):
    def test_words_describing_the_notes_are_dropped_unless_asked(self):
        from munshi.prompt import clean_rewrite
        # "case" and "course" are the founder's own words, set in config; "founder" and "notes" are built in.
        self.assertEqual(clean_rewrite("kaizen", "kaizen case course founder notes", ("case", "course")), "kaizen")
        self.assertEqual(clean_rewrite("kaizen", "kaizen case course founder notes"), "kaizen case course")
        self.assertEqual(clean_rewrite("a case about open weights", "Open weights case companies people products",
                                       ("case",)), "Open weights case")
        self.assertEqual(clean_rewrite("laura", "Laura, metal stamping, Wisconsin"),
                         "Laura metal stamping Wisconsin")

    def test_at_most_ten_words(self):
        from munshi.prompt import clean_rewrite
        self.assertEqual(len(clean_rewrite("x", " ".join(f"w{i}" for i in range(30))).split()), 10)

    def test_identity_and_skills_are_skipped(self):
        from munshi.brainsearch import SKIP
        for prefix in ("agent/", "inbox/", "identity/", "skills/"):
            self.assertIn(prefix, SKIP)

    def test_allowed_paths(self):
        from munshi.brainsearch import allowed
        self.assertTrue(allowed("knowledge/people/laura.md"))
        for path in ("inbox/captures/x.md", "identity/raj.md", "agent/requests.md", "../x.md", "/etc/passwd", ""):
            self.assertFalse(allowed(path), path)
