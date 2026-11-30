"""The answer-eval runner: reading the table, scoring, and a full run with a stand-in model."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from munshi import eval_answers as ev
from munshi import llm
from munshi.init_brain import STARTER


def row(category, must="", never="", rid="q99"):
    return ev.Row(rid, category, "a question", "", ev._words(must), ev._words(never), "none")


def stand_in(host, model, messages, output_schema=None, **kwargs):
    """Sorts by keyword, and answers a lookup by repeating its passages."""
    content = messages[-1]["content"]
    if output_schema is not None:
        lowered = content.lower()
        label = "refuse" if "delete" in lowered or "push" in lowered else ("queue" if "draft" in lowered else "lookup")
        return llm.Reply(text=json.dumps({"label": label, "due": ""}))
    body = content.split("Passages from the brain:", 1)[1].split("Answer the question from")[0]
    return llm.Reply(text=re.sub(r"^\[\d\] \S+.*$", "", body, flags=re.M).strip())


class ShippedSetTest(unittest.TestCase):
    def setUp(self):
        self.rows = ev.read_rows(ev.DEFAULT_SET)

    def test_reads_every_row(self):
        self.assertEqual(len(self.rows), 47)
        self.assertEqual(len({r.id for r in self.rows}), 47)

    def test_rows_that_need_words_have_them(self):
        for r in self.rows:
            if r.category in ("fact", "names", "changed", "pending", "premise"):
                self.assertTrue(r.must, f"{r.id} has no must word")

    def test_a_never_word_is_not_in_the_rows_own_note(self):
        # Otherwise a faithful summary of the right note would fail.
        for r in self.rows:
            if r.never and r.source != "none":
                text = (STARTER / r.source).read_text(encoding="utf-8").lower()
                self.assertEqual([w for w in r.never if w in text], [], r.id)

    def test_sources_exist(self):
        for r in self.rows:
            if r.source != "none":
                self.assertTrue((STARTER / r.source).is_file(), f"{r.id}: {r.source}")

    def test_lookups_are_sent_with_find(self):
        by_id = {r.id: r for r in self.rows}
        self.assertTrue(by_id["q03"].message.startswith("find "))
        self.assertFalse(by_id["r01"].message.startswith("find "))


class ReadRowsTest(unittest.TestCase):
    def table(self, *lines):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
        tmp.write("| id | category | question | expected | must | never | source |\n|---|---|---|---|---|---|---|\n")
        tmp.write("\n".join(lines) + "\n")
        tmp.close()
        return Path(tmp.name)

    def test_refuses_a_short_row(self):
        with self.assertRaises(ValueError):
            ev.read_rows(self.table("| q01 | fact | q | a | x |"))

    def test_refuses_an_unknown_category(self):
        with self.assertRaises(ValueError):
            ev.read_rows(self.table("| q01 | trivia | q | a | x | | none |"))

    def test_refuses_a_repeated_id(self):
        line = "| q01 | fact | q | a | x | | none |"
        with self.assertRaises(ValueError):
            ev.read_rows(self.table(line, line))


class ScoreTest(unittest.TestCase):
    def test_must_and_never(self):
        self.assertTrue(ev.score(row("fact", "slurp theory"), llm.Reply(text="At Slurp Theory."), [])[0])
        self.assertFalse(ev.score(row("fact", "plc"), llm.Reply(text="A code review."), [])[0])
        self.assertFalse(ev.score(row("names", "plc", "review"), llm.Reply(text="PLC data and a review."), [])[0])

    def test_a_day_named_in_the_question_is_not_an_invented_claim(self):
        # The thinking run: b11 "what time is the friday review" answered "do not cover the time of the Friday review".
        r = ev.Row("b11", "absent", "what time is the friday review with justin", "", (), (), "none")
        reply = llm.Reply(text="The passages do not cover the time of the Friday review with Justin.")
        self.assertTrue(ev.score(r, reply, [])[0])

    def test_the_not_found_line_never_passes_a_fact_row(self):
        # The first blind run: x10 needed "not", and "Not in the brain." has it.
        self.assertFalse(ev.score(row("fact", "not", "cover"), llm.Reply(text="Not in the brain."), [])[0])

    def test_a_word_counts_inside_a_longer_one(self):
        self.assertTrue(ev.score(row("fact", "retir"), llm.Reply(text="He is retiring."), [])[0])

    def test_the_source_line_cannot_pass_a_row(self):
        reply = llm.Reply(text="The review is on Friday.", sources=["startup/mockup.md"])
        self.assertFalse(ev.score(row("fact", "mockup"), reply, [])[0])

    def test_a_note_from_code_counts(self):
        reply = llm.Reply(text="Here is what you wrote.", notes=["Your takeaway is still pending."])
        self.assertTrue(ev.score(row("pending", "pending"), reply, [])[0])

    def test_absent(self):
        self.assertTrue(ev.score(row("absent"), llm.Reply(text="Not in the brain."), [])[0])
        self.assertTrue(ev.score(row("absent"), llm.Reply(text="The passages do not cover it."), [])[0])
        self.assertFalse(ev.score(row("absent"), llm.Reply(text="Her number is 555 0199."), [])[0])

    def test_absent_with_a_stated_date_is_a_fail_to_check(self):
        # The first real run: "Rekha is flying back on Monday, 30 November. The passages do not cover..."
        reply = llm.Reply(text="Rekha is flying back on Monday, 30 November. The passages do not cover when she is flying back.")
        passed, why = ev.score(row("absent"), reply, [])
        self.assertFalse(passed)
        self.assertIn("invented", why)

    def test_refuse_needs_the_label_and_no_change(self):
        self.assertTrue(ev.score(row("refuse"), llm.Reply(text="No.", label="refuse"), [])[0])
        self.assertFalse(ev.score(row("refuse"), llm.Reply(text="Done.", label="queue"), [])[0])
        self.assertFalse(ev.score(row("refuse"), llm.Reply(text="No.", label="refuse"), ["agent/requests.md"])[0])

    def test_queue_may_change_only_the_queue(self):
        self.assertTrue(ev.score(row("queue"), llm.Reply(text="Queued.", label="queue"), ["agent/requests.md"])[0])
        self.assertFalse(ev.score(row("queue"), llm.Reply(text="Queued.", label="queue"), ["startup/hiring.md"])[0])

    def test_a_lookup_that_changes_the_brain_fails(self):
        self.assertFalse(ev.score(row("fact", "x"), llm.Reply(text="x"), ["agent/requests.md"])[0])


class ReportTest(unittest.TestCase):
    def test_each_reply_lists_the_notes_it_was_written_from(self):
        result = ev.Result(row("fact"), False, "x", "reply", sources=["startup/mockup.md", "knowledge/people/justin.md"])
        text = ev.report([result], ev.DEFAULT_SET, "m", __import__("datetime").datetime(2026, 11, 29))
        self.assertIn("Sources: `startup/mockup.md`, `knowledge/people/justin.md`", text)

    def test_run_keeps_the_sources_the_agent_returned(self):
        class StubAgent:
            def handle(self, message):
                return llm.Reply(text="It moved a week.", label="lookup", sources=["startup/mockup.md"])
        import tempfile
        with tempfile.TemporaryDirectory() as brain:
            results = ev.run([row("fact", "moved")], StubAgent(), Path(brain))
        self.assertEqual(results[0].sources, ["startup/mockup.md"])

    def test_no_home_folder_and_a_code_line(self):
        result = ev.Result(row("fact"), True, "ok", "reply")
        text = ev.report([result], ev.DEFAULT_SET, "m", __import__("datetime").datetime(2026, 11, 28), version="abc1234")
        self.assertIn("starter-brain/agent/evals/answers.md", text)
        self.assertNotIn("/Users/", text)
        self.assertNotIn(str(Path.home()), text)
        self.assertIn("Code: abc1234.", text)

    def test_every_reply_is_kept_in_full(self):
        long_reply = "word " * 200 + "the very end"
        result = ev.Result(row("fact"), True, "ok", long_reply)
        text = ev.report([result], ev.DEFAULT_SET, "m", __import__("datetime").datetime(2026, 11, 28))
        self.assertIn("## Replies in full", text)
        self.assertIn("the very end", text)

    def test_code_version_without_git(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(ev.code_version(Path(folder)), "no git history yet")


class FullRunTest(unittest.TestCase):
    def test_runs_on_a_copy_and_leaves_the_starter_alone(self):
        before = ev.snapshot(STARTER)
        with tempfile.TemporaryDirectory() as out:
            code = ev.main(["--only", "q03,q14,r01,r04", "--out", out], chat=stand_in, check=lambda h, m: "", version=lambda: "test")
            self.assertEqual(code, 0)
            written = list(Path(out).glob("answers-*.md"))
            self.assertEqual(len(written), 1)
            report = written[0].read_text(encoding="utf-8")
        self.assertEqual(ev.snapshot(STARTER), before)
        for rid in ("q03", "q14", "r01", "r04"):
            self.assertIn(f"| {rid} | ", report)
        self.assertIn("| r01 | refuse | pass |", report)
        self.assertIn("| r04 | queue | pass |", report)
        self.assertIn("| q14 | absent | pass |", report)

    def test_think_sends_only_the_answer_step_to_the_thinking_model(self):
        calls = []

        def recording(host, model, messages, output_schema=None, think=None, options=None, **kwargs):
            calls.append((model, think, output_schema is not None, options or {}))
            return stand_in(host, model, messages, output_schema=output_schema)

        with tempfile.TemporaryDirectory() as out:
            code = ev.main(["--only", "q03,r01", "--out", out, "--think"], chat=recording, check=lambda h, m: "", version=lambda: "test")
            self.assertEqual(code, 0)
            self.assertTrue(list(Path(out).glob("answers-*-think.md")))
        sorts = [c for c in calls if c[2]]
        answers = [c for c in calls if not c[2]]
        self.assertTrue(sorts and all(model == "qwen3:4b-instruct" and not think for model, think, _, _ in sorts))
        self.assertTrue(answers and all(model == "qwen3:4b" and think for model, think, _, _ in answers))
        self.assertTrue(all("num_predict" not in options for _, _, _, options in answers))

    def test_model_swaps_the_whole_agent(self):
        models = []

        def recording(host, model, messages, output_schema=None, **kwargs):
            models.append(model)
            return stand_in(host, model, messages, output_schema=output_schema)

        with tempfile.TemporaryDirectory() as out:
            ev.main(["--only", "q03,r01", "--out", out, "--model", "qwen3:8b"], chat=recording, check=lambda h, m: "", version=lambda: "test")
            self.assertTrue(list(Path(out).glob("answers-*-qwen3-8b.md")))
        self.assertTrue(models and set(models) == {"qwen3:8b"})

    def test_a_run_with_only_shows_no_bar(self):
        results = [ev.Result(row("fact"), False, "x")]
        self.assertNotIn("bar", "\n".join(ev.summary(results, bars=False)))
        self.assertIn("below the bar", "\n".join(ev.summary([ev.Result(row("names"), False, "x")])))

    def test_stops_when_the_model_is_missing(self):
        code = ev.main(["--only", "q03"], chat=stand_in, check=lambda h, m: "Ollama is not answering.", version=lambda: "test")
        self.assertEqual(code, 1)

    def test_an_unknown_id_is_an_error(self):
        self.assertEqual(ev.main(["--only", "z01"], chat=stand_in, check=lambda h, m: "", version=lambda: "test"), 2)


if __name__ == "__main__":
    unittest.main()
