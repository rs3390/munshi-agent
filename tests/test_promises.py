import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from munshi import eval_commitments as ev
from munshi.dates import find_due_date
from munshi.llm import Reply
from munshi.promises import Promise, build_messages, offer, parse

MONDAY = date(2026, 11, 16)

SET = """# test set
Every note is treated as sent **Monday 2026-11-16, 09:00**.

| id | split | category | by | note | expected | who | what | due |
|---|---|---|---|---|---|---|---|---|
| c01 | tune | clear | claude | deck to justin fri | mine | Justin | send the deck | 2026-11-20 |
| c05 | tune | clear | claude | gloria - dinner booking before wed | mine | Gloria | dinner booking | 2026-11-17 |
| c11 | tune | implicit | claude | reply ravi | mine | Ravi | reply | none |
| c19 | tune | multi | claude | ravi model monday, rekha memo wed | mine; mine | Ravi; Rekha | model; memo | 2026-11-23; 2026-11-18 |
| c25 | tune | self | claude | renew gym | mine | Self | renew gym | none |
| c27 | test | conditional | claude | if he replies i'll send it | mine | Him | send it | 2026-11-23 |
| o01 | tune | owed | claude | justin sending JD fri | owed | Justin | JD | 2026-11-20 |
| o07 | tune | mixed | claude | rekha deck tonight; her notes by thu | mine; owed | Rekha; Rekha | deck; notes | 2026-11-16; 2026-11-19 |
| o09 | tune | owed | raj | lauren to send memo by eod | owed | Lauren | memo | 2026-11-16 |
| u01 | tune | unclear | claude | lauren memo comments eod | unclear | Lauren | comments | 2026-11-16 |
| u03 | tune | unclear | claude | ravi - model by thu | unclear | Ravi | model | 2026-11-19 |
| n01 | tune | done | claude | justin deck sent | none | | | |
| n03 | tune | hedge | claude | coffee w ravi next wk? | none | | | |
| n11 | tune | released | claude | ravi model - not needed | none | | | |
| n12 | tune | news | claude | office hours -> fri | none | | | |
| n13 | test | news | claude | report shipped | none | | | |

## Worked examples

| id | kind | person | what | when | conditional |
|---|---|---|---|---|---|
| `c01` | mine | Justin | send the deck | fri | no |
| `c05` | mine | Gloria | dinner booking | before wed | no |
| `c11` | mine | Ravi | reply | | no |
| `c19` | mine | Ravi | send the model | monday | no |
| `c19` | mine | Rekha | send the memo | wed | no |
| `c25` | mine | me | renew gym | | no |
| `o01` | owed | Justin | send the JD | fri | no |
| `o07` | mine | Rekha | review her deck | tonight | no |
| `o07` | owed | Rekha | her notes | by thu | no |
| `o09` | owed | Lauren | send the memo | by eod | no |
| `u01` | unclear | Lauren | memo comments | eod | no |
| `u03` | unclear | Ravi | the model | by thu | no |
| `n01` | none | | | | |
| `n03` | none | | | | |
| `n11` | none | | | | |
| `n12` | none | | | | |
"""


class FounderDateRulesTest(unittest.TestCase):
    def test_rules_from_the_eval_file(self):
        cases = {
            "fri": "2026-11-20", "by thursday": "2026-11-19", "tonight": "2026-11-16",
            "eod": "2026-11-16", "by 8 tonight": "2026-11-16", "tmrw": "2026-11-17",
            "before wed": "2026-11-17", "sun": "2026-11-22", "by sun": "2026-11-22",
            "this wk": "2026-11-20", "end of week": "2026-11-20", "in 2 days": "2026-11-18",
            "the 23rd": "2026-11-23", "by the 30th": "2026-11-30", "dec 3": "2026-12-03",
            "monday": "2026-11-23", "by next tue": "2026-11-24", "next friday": "2026-11-27",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(str(find_due_date(text, MONDAY)), expected)

    def test_everyday_words_are_not_days(self):
        for text in ["call mom sun", "space solar to the sun", "sat with ravi", "before i fly out",
                     "before it lapses"]:
            with self.subTest(text=text):
                self.assertIsNone(find_due_date(text, MONDAY))


class ReaderTest(unittest.TestCase):
    def test_code_decides_the_date_not_the_model(self):
        text = json.dumps({"promises": [
            {"kind": "mine", "who": "Justin", "what": "deck", "when": "fri", "conditional": False},
            {"kind": "owed", "who": "Lauren", "what": "memo", "when": "", "conditional": False},
            {"kind": "mine", "who": "him", "what": "send it", "when": "", "conditional": True},
            {"kind": "maybe", "who": "x", "what": "y", "when": "", "conditional": False},
        ]})
        found = parse(text, MONDAY)
        self.assertEqual([p.kind for p in found], ["mine", "owed", "mine"])
        self.assertEqual(found[0].due, date(2026, 11, 20))
        self.assertIsNone(found[1].due)
        self.assertEqual(found[2].due, date(2026, 11, 23))  # conditional: a week on

    def test_offers_are_written_by_code(self):
        self.assertEqual(offer(Promise("mine", "Justin", "send the deck", due=date(2026, 11, 20))),
                         "Remind you on Fri 20 Nov: send the deck?")
        self.assertIn("Sat 21 Nov", offer(Promise("owed", "Justin", "JD", due=date(2026, 11, 20))))
        self.assertIn("or are you", offer(Promise("unclear", "Lauren", "comments")))
        self.assertTrue(offer(Promise("mine", "Ravi", "reply")).startswith("When should I"))

    def test_opening_is_fixed_and_the_note_comes_last(self):
        one = build_messages("a", MONDAY, [("x", {"promises": []})])
        two = build_messages("b", MONDAY, [("x", {"promises": []})])
        self.assertEqual(one[:-1], two[:-1])
        self.assertEqual(one[-1]["content"], "Note: a")


def oracle(rows):
    """A fake model that gives the expected answer for every note."""
    answers = {}
    for row in rows:
        promises = []
        for kind, who, what, due in row.expected:
            conditional = row.category == "conditional"
            when = "" if conditional or due is None else due.isoformat()
            promises.append({"kind": kind, "who": who, "what": what, "when": when, "conditional": conditional})
        answers[f"Note: {row.note}"] = json.dumps({"promises": promises})

    def chat(host, model, messages, **kwargs):
        chat.calls.append({"model": model, "messages": messages, **kwargs})
        return Reply(text=answers[messages[-1]["content"]], model=model, stats={"total_s": 1.0})

    chat.calls = []
    return chat


def silent(host, model, messages, **kwargs):
    return Reply(text='{"promises": []}', model=model, stats={"total_s": 1.0})


class EvalRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "commitments.md"
        self.path.write_text(SET, encoding="utf-8")
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def run_eval(self, chat, *extra):
        ev.main(["--set", str(self.path), "--out", str(self.out), *extra], chat=chat)
        return next(self.out.glob("*.md")).read_text()

    def test_a_perfect_model_passes(self):
        today, rows = ev.load_set(self.path)
        self.assertEqual(today, MONDAY)
        chat = oracle(rows)
        text = self.run_eval(chat, "--setup", "B")
        self.assertIn("sorting: 16/16", text)
        self.assertIn("due dates: 11/11", text)
        self.assertIn("false offers: 0/5", text)
        self.assertNotIn("FAIL", text)

    def test_a_silent_model_fails_but_makes_no_false_offers(self):
        text = self.run_eval(silent, "--setup", "A")
        self.assertIn("FAIL", text)
        self.assertIn("false offers: 0/5", text)

    def test_setup_a_has_no_examples_and_b_has_only_tune_ones(self):
        _, rows = ev.load_set(self.path)
        chat = oracle(rows)
        self.run_eval(chat, "--setup", "A", "--only", "c01")
        self.assertEqual(len(chat.calls[-1]["messages"]), 2)
        self.run_eval(chat, "--setup", "B", "--only", "c01")
        shown = " ".join(m["content"] for m in chat.calls[-1]["messages"][1:-1])
        for row in rows:
            if row.split == "test":
                self.assertNotIn(row.note, shown)

    def test_refuses_a_test_note_as_an_example(self):
        self.path.write_text(SET.replace("| c01 | tune |", "| c01 | test |"), encoding="utf-8")
        with self.assertRaises(SystemExit):
            ev.main(["--set", str(self.path), "--out", str(self.out), "--setup", "B"], chat=silent)

    def test_three_readings_that_disagree_become_a_question(self):
        replies = iter(['{"promises": []}',
                        '{"promises": [{"kind": "mine", "who": "Lauren", "what": "x", "when": "", "conditional": false}]}',
                        '{"promises": [{"kind": "owed", "who": "Lauren", "what": "x", "when": "", "conditional": false}]}'])

        def chat(host, model, messages, **kwargs):
            return Reply(text=next(replies), model=model, stats={"total_s": 1.0})

        text = self.run_eval(chat, "--setup", "D", "--only", "u01")
        self.assertIn("sorting: 1/1", text)
        self.assertIn("asked: 1", text)

    def test_thinking_setup_uses_the_reasoning_model(self):
        _, rows = ev.load_set(self.path)
        chat = oracle(rows)
        self.run_eval(chat, "--setup", "C", "--only", "c01")
        self.assertEqual(chat.calls[-1]["model"], "qwen3:4b")
        self.assertTrue(chat.calls[-1]["think"])


class WorkedExamplesTest(unittest.TestCase):
    """Added 2026-11-29. The answers lived in code and a brain's notes in its file,
    matched by id; a brain with other notes got "deck to sam fri" answered as Justin."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "commitments.md"
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_examples_come_from_the_file_beside_their_notes(self):
        self.path.write_text(SET, encoding="utf-8")
        pairs, problems = ev.worked_examples(self.path)
        self.assertEqual(problems, {})
        self.assertEqual(len(pairs), 16 - 2)  # every tune note with a row, test notes never
        self.assertIn(("deck to justin fri", {"promises": [{"kind": "mine", "who": "Justin", "what": "send the deck",
                                                            "when": "fri", "conditional": False}]}), pairs)

    def test_the_examples_table_is_not_read_as_notes(self):
        self.path.write_text(SET, encoding="utf-8")
        _, rows = ev.load_set(self.path)
        self.assertEqual(len(rows), 16)

    def test_a_person_not_in_the_note_refuses_the_run(self):
        self.path.write_text(SET.replace("| deck to justin fri |", "| deck to sam fri |"), encoding="utf-8")
        with self.assertRaises(SystemExit) as caught:
            ev.main(["--set", str(self.path), "--out", str(self.out), "--setup", "B3"], chat=silent)
        self.assertIn("c01: person Justin is not in the note 'deck to sam fri'", str(caught.exception))

    def test_a_setup_with_examples_needs_the_table(self):
        self.path.write_text(SET.split("## Worked examples")[0], encoding="utf-8")
        with self.assertRaises(SystemExit):
            ev.main(["--set", str(self.path), "--out", str(self.out), "--setup", "B"], chat=silent)
        ev.main(["--set", str(self.path), "--out", str(self.out), "--setup", "A", "--only", "c01"], chat=silent)

    def test_example_rows_are_invisible_to_a_notes_only_parser(self):
        # An older agent reading the same brain file uses only the notes regex; plain ids would break it.
        import re
        text = ev.DEFAULT_SET.read_text(encoding="utf-8")
        table = text.split(ev.EXAMPLES_HEADING, 1)[1].split("\n## ", 1)[0]
        self.assertFalse([line for line in table.splitlines() if re.match(r"\| [cnou]\d\d \|", line)])

    def test_the_starter_set_pairs_all_match(self):
        pairs, problems = ev.worked_examples(ev.DEFAULT_SET)
        self.assertEqual(problems, {})
        self.assertEqual(len(pairs), 14)

    def test_the_default_set_is_the_starter_one_and_runs_on_a_fresh_clone(self):
        self.assertTrue(ev.DEFAULT_SET.is_file())
        self.assertEqual(ev.DEFAULT_SET.relative_to(ev.REPO_ROOT).as_posix(), "starter-brain/agent/evals/commitments.md")
        ev.main(["--out", str(self.out), "--setup", "A", "--only", "c01"], chat=silent)
        self.assertTrue(list(self.out.glob("commitments-A-*.md")))


class PersonFieldTest(unittest.TestCase):
    def test_b3_asks_for_person_and_shows_it_in_examples(self):
        from munshi.promises import RULES_V3
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "c.md"
        path.write_text(SET, encoding="utf-8")
        _, rows = ev.load_set(path)
        chat = oracle(rows)
        ev.main(["--set", str(path), "--out", tmp.name, "--setup", "B3", "--only", "c01"], chat=chat)
        call = chat.calls[-1]
        self.assertEqual(call["messages"][0]["content"], RULES_V3)
        item = call["output_schema"]["properties"]["promises"]["items"]
        self.assertIn("person", item["properties"])
        self.assertNotIn("who", item["properties"])
        self.assertIn("person", item["required"])
        shown = [m["content"] for m in call["messages"][1:-1] if m["role"] == "assistant"]
        self.assertTrue(all('"who"' not in text for text in shown))
        self.assertTrue(any('"person"' in text for text in shown))
        tmp.cleanup()

    def test_b2_keeps_who(self):
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "c.md"
        path.write_text(SET, encoding="utf-8")
        _, rows = ev.load_set(path)
        chat = oracle(rows)
        ev.main(["--set", str(path), "--out", tmp.name, "--setup", "B2", "--only", "c01"], chat=chat)
        self.assertIn("who", chat.calls[-1]["output_schema"]["properties"]["promises"]["items"]["properties"])
        tmp.cleanup()

    def test_either_field_name_is_read(self):
        found = parse('{"promises": [{"kind": "owed", "person": "Gloria", "what": "x", "when": "", "conditional": false}]}', MONDAY)
        self.assertEqual(found[0].who, "Gloria")


class RevisedRulesTest(unittest.TestCase):
    def test_b2_sends_the_revised_rules_and_b_the_old(self):
        from munshi.promises import RULES, RULES_V2
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "c.md"
        path.write_text(SET, encoding="utf-8")
        _, rows = ev.load_set(path)
        for setup, rules in (("B", RULES), ("B2", RULES_V2)):
            chat = oracle(rows)
            ev.main(["--set", str(path), "--out", tmp.name, "--setup", setup, "--only", "c01"], chat=chat)
            self.assertEqual(chat.calls[-1]["messages"][0]["content"], rules)
        self.assertIn("Appointments", RULES_V2)
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
