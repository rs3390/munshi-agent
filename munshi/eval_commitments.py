"""Scores promise-spotting against the brain's agent/evals/commitments.md.

Run on the Pi, with Ollama up:

    python3 -m munshi.eval_commitments --setup A
    python3 -m munshi.eval_commitments --setup B
    python3 -m munshi.eval_commitments --setup C          # slow: thinking
    python3 -m munshi.eval_commitments --setup D --base B # three readings

The setups and the pass marks are defined in the eval file. Results go to
eval-results/ in this repository (git-ignored) and a summary is printed.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

from . import llm
from .config import load_config
from .promises import RULES, RULES_V2, RULES_V3, Promise, Reading, offer, read_note, schema_for

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SET = REPO_ROOT / "starter-brain" / "agent" / "evals" / "commitments.md"
SELF_NAMES = {"", "me", "myself", "self", "i", "founder", "the founder"}  # plus the config founder_name

# Worked notes for setups B to D live in the eval file itself, under this
# heading, beside the notes they answer: one row per promise, `none` for a
# note with none. Code holds none, so each brain carries its own matched pairs.
# Moved out of code on 2026-11-29: the code had one brain's answers, and a
# brain with other notes under the same ids got pairs that contradicted
# themselves ("deck to sam fri" answered as a promise to Justin).
EXAMPLES_HEADING = "## Worked examples"

SETUPS = {
    # name: (model role, use examples, think, temperature, longest reply, rules)
    "A": ("default", False, None, 0.0, 300, RULES),
    "B": ("default", True, None, 0.0, 300, RULES),
    "C": ("reasoning", True, True, 0.0, 2048, RULES),
    "B2": ("default", True, None, 0.0, 300, RULES_V2),
    "B3": ("default", True, None, 0.0, 300, RULES_V3),
}
# Setups whose form calls the other person "person" rather than "who".
PERSON_FIELD = {"B3": "person"}


@dataclass
class Row:
    id: str
    split: str
    category: str
    by: str
    note: str
    expected: list  # of (kind, who, what, due or None)


def _cells(line: str) -> list:
    # Notes must not contain "|"; the table would not render if they did.
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def load_set(path: Path):
    text = path.read_text(encoding="utf-8")
    sent = re.search(r"sent \*\*\w+ (\d{4}-\d{2}-\d{2})", text)
    if not sent:
        raise SystemExit(f"no 'sent' date found in {path}")
    rows = []
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line.strip()
        if section == EXAMPLES_HEADING or not re.match(r"\| [cnou]\d\d \|", line):
            continue
        cells = _cells(line)
        if len(cells) != 9:
            raise SystemExit(f"row has {len(cells)} cells, expected 9: {line[:60]}")
        rid, split, category, by, note, expected, who, what, due = cells
        promises = []
        if expected != "none":
            parts = [[p.strip() for p in col.split(";")] for col in (expected, who, what, due)]
            if len({len(p) for p in parts}) != 1:
                raise SystemExit(f"{rid}: expected, who, what and due list different counts")
            for kind, w, t, d in zip(*parts):
                day = None if d in ("none", "ask", "") else date.fromisoformat(d)
                promises.append((kind, w, t, day))
        rows.append(Row(rid, split, category, by, note, promises))
    return date.fromisoformat(sent.group(1)), rows


def load_examples(path: Path) -> dict:
    """{note id: [promise dict, ...]} from the worked-examples table, in file order.

    Columns: id, kind, person, what, when (as written in the note), conditional.
    A note whose kind is `none` maps to an empty list."""
    examples: dict = {}
    section = ""
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line.strip()
            continue
        # The id is in backticks (`c01`) so that a parser reading only the notes table,
        # such as an older version of this one, skips these rows instead of failing on them.
        if section != EXAMPLES_HEADING or not re.match(r"\| `?[cnou]\d\d`? \|", line):
            continue
        cells = _cells(line)
        if len(cells) != 6:
            raise ValueError(f"worked example has {len(cells)} cells, expected 6: {line[:60]}")
        rid, kind, person, what, when, conditional = cells
        rid = rid.strip("`")
        answers = examples.setdefault(rid, [])
        if kind != "none":
            answers.append({"kind": kind, "who": person, "what": what, "when": when,
                            "conditional": conditional.lower() in ("yes", "true")})
    return examples


def _named_in(person: str, note: str) -> bool:
    """True if the note names the person, or the person is the founder."""
    if person.strip().lower() in SELF_NAMES:
        return True
    first = person.split()[0].lower() if person.split() else ""
    return bool(first) and re.search(rf"\b{re.escape(first)}\b", note.lower()) is not None


def example_problems(examples: dict, rows: list) -> dict:
    """{note id: why} for every worked example that must not be shown to the model."""
    by_id = {row.id: row for row in rows}
    problems = {}
    for rid, answers in examples.items():
        row = by_id.get(rid)
        if row is None:
            problems[rid] = "no note with this id"
        elif row.split != "tune":
            problems[rid] = "not a tune note"
        else:
            missing = [a["who"] for a in answers if not _named_in(a["who"], row.note)]
            if missing:
                problems[rid] = f"person {', '.join(missing)} is not in the note '{row.note}'"
    return problems


def worked_examples(path: Path, field: str = "who") -> tuple:
    """([(note, answer form), ...], {note id: why dropped}) for setups B to D.

    field is the form's name for the other person: "who", or "person" for B3."""
    _, rows = load_set(path)
    examples = load_examples(path)
    problems = example_problems(examples, rows)
    notes = {row.id: row.note for row in rows}
    pairs = [
        (notes[rid], {"promises": [{(field if k == "who" else k): v for k, v in item.items()} for item in answer]})
        for rid, answer in examples.items()
        if rid not in problems
    ]
    return pairs, problems


def who_matches(expected: str, got: str, founder: str = "") -> bool:
    """founder is the founder's own name (config founder_name); it counts as "self"."""
    e, g = expected.lower().strip(), got.lower().strip()
    if e == "self":
        return g in SELF_NAMES or (bool(founder.strip()) and g == founder.lower().strip())
    e, g = e.removeprefix("the "), g.removeprefix("the ")
    return bool(g) and (e in g or g in e or e.split()[0] == g.split()[0])


def pair(expected: list, got: list, founder: str = "") -> list:
    """Match each expected promise with a found one of the same kind, in order."""
    pool = list(got)
    pairs = []
    for item in expected:
        match = next((p for p in pool if p.kind == item[0] and who_matches(item[1], p.who, founder)), None)
        match = match or next((p for p in pool if p.kind == item[0]), None)
        if match:
            pool.remove(match)
        pairs.append((item, match))
    return pairs


def vote(readings: list) -> Reading:
    """Setup D: the answer two of three readings agree on, or a question."""
    def signature(r):
        return tuple(sorted((p.kind, str(p.due)) for p in r.promises)) if not r.error else ("error",)

    counts = Counter(signature(r) for r in readings)
    best, count = counts.most_common(1)[0]
    stats = llm.combine_stats(*(r.stats for r in readings))
    if count >= 2 and best != ("error",):
        chosen = next(r for r in readings if signature(r) == best)
        return Reading(promises=chosen.promises, stats=stats, raw=chosen.raw)
    return Reading(promises=[Promise(kind="ask")], stats=stats, raw="readings disagreed")


def score(rows: list, readings: dict, founder: str = "") -> dict:
    result = {"notes": 0, "right": 0, "test": 0, "test_right": 0, "none_notes": 0, "false_offers": 0,
              "dated": 0, "dated_right": 0, "undated": 0, "undated_right": 0, "who": 0, "who_right": 0,
              "errors": 0, "asked": 0, "by_category": {}}
    for row in rows:
        reading = readings[row.id]
        got = reading.promises
        exp_kinds = sorted(k for k, *_ in row.expected)
        got_kinds = sorted(p.kind for p in got)
        right = not reading.error and exp_kinds == got_kinds
        if got_kinds == ["ask"]:
            result["asked"] += 1
            right = bool(exp_kinds) and set(exp_kinds) == {"unclear"}
        reading.right = right
        result["notes"] += 1
        result["right"] += right
        result["errors"] += bool(reading.error)
        if row.split == "test":
            result["test"] += 1
            result["test_right"] += right
        cat = result["by_category"].setdefault(row.category, [0, 0])
        cat[0] += 1
        cat[1] += right
        if not row.expected:
            result["none_notes"] += 1
            result["false_offers"] += bool(got)
        for item, match in pair(row.expected, got if got_kinds != ["ask"] else [], founder):
            if item[3] is not None:
                result["dated"] += 1
                result["dated_right"] += bool(match and match.due == item[3])
            else:
                result["undated"] += 1
                result["undated_right"] += bool(match and match.due is None)
            if match:
                result["who"] += 1
                result["who_right"] += who_matches(item[1], match.who, founder)
    return result


def passes(result: dict, full: bool) -> list:
    checks = [
        ("sorting", result["right"], math.ceil(0.9 * result["notes"]), result["notes"]),
        ("due dates", result["dated_right"], math.ceil(0.9 * result["dated"]), result["dated"]),
    ]
    if result["test"]:
        checks.append(("test notes", result["test_right"], math.ceil(0.9 * result["test"]), result["test"]))
    lines = []
    for name, got, need, out_of in checks:
        mark = "pass" if got >= need else "FAIL"
        lines.append(f"{name}: {got}/{out_of} (need {need}) {mark}")
    if full or result["none_notes"]:
        mark = "pass" if result["false_offers"] <= 2 else "FAIL"
        lines.append(f"false offers: {result['false_offers']}/{result['none_notes']} (at most 2) {mark}")
    lines.append(f"no-date offers ask when: {result['undated_right']}/{result['undated']}")
    lines.append(f"who right: {result['who_right']}/{result['who']}")
    if result["asked"]:
        lines.append(f"readings disagreed, asked: {result['asked']}")
    if result["errors"]:
        lines.append(f"model errors: {result['errors']}")
    return lines


def _fmt(promises: list) -> str:
    return "; ".join(p.kind for p in promises) or "none"


def _due(promises) -> str:
    return "; ".join(str(p.due) if p.due else "-" for p in promises) or ""


def report(setup, model, rows, readings, result, seconds, today) -> str:
    lines = [
        f"# Commitment eval, setup {setup}",
        "",
        f"Run {datetime.now():%Y-%m-%d %H:%M} on {model}; notes treated as sent {today}.",
        f"{len(rows)} notes in {seconds / 60:.1f} min, {seconds / max(len(rows), 1):.1f} s a note.",
        "",
        *[f"- {line}" for line in passes(result, len(rows) >= 50)],
        "",
        "| category | right |",
        "|---|---|",
        *[f"| {k} | {v[1]}/{v[0]} |" for k, v in sorted(result["by_category"].items())],
        "",
        "| id | split | ok | expected | got | due expected | due got | who | what | offer | s |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        r = readings[row.id]
        got = r.promises
        exp = "; ".join(k for k, *_ in row.expected) or "none"
        exp_due = "; ".join(str(d) if d else "-" for *_, d in row.expected)
        offers = " / ".join(offer(p) for p in got if p.kind in ("mine", "owed", "unclear"))
        if r.error:
            offers = f"error: {r.error[:60]}"
        lines.append(
            f"| {row.id} | {row.split} | {'✓' if r.right else '✗'} | {exp} | {_fmt(got)} | {exp_due} | "
            f"{_due(got)} | {'; '.join(p.who for p in got)} | {'; '.join(p.what for p in got)} | "
            f"{offers} | {r.stats.get('total_s', '')} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: Optional[list] = None, chat: Callable = llm.chat) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default=str(DEFAULT_SET), help="the eval file")
    parser.add_argument("--setup", choices=["A", "B", "C", "D", "B2", "B3"], required=True)
    parser.add_argument("--base", choices=["B", "C", "B2", "B3"], default="B", help="for D: whose prompt to read three times")
    parser.add_argument("--split", choices=["all", "tune", "test"], default="all")
    parser.add_argument("--only", default="", help="comma-separated note ids")
    parser.add_argument("--config", default=None)
    parser.add_argument("--out", default=str(REPO_ROOT / "eval-results"))
    args = parser.parse_args(argv)

    config = load_config(args.config)
    today, rows = load_set(Path(args.set).expanduser())
    if args.split != "all":
        rows = [row for row in rows if row.split == args.split]
    if args.only:
        wanted = {x.strip() for x in args.only.split(",")}
        rows = [row for row in rows if row.id in wanted]

    base = args.base if args.setup == "D" else args.setup
    role, use_examples, think, temperature, longest, rules = SETUPS[base]
    model = config.default_model if role == "default" else config.reasoning_model
    keep_alive = config.keep_alive if role == "default" else "30m"
    field = PERSON_FIELD.get(base, "who")
    examples = None
    if use_examples:
        examples, problems = worked_examples(Path(args.set).expanduser(), field)
        if problems:
            raise SystemExit("worked examples refused, so the run would not be fair: "
                             + "; ".join(f"{rid}: {why}" for rid, why in problems.items()))
        if not examples:
            raise SystemExit(f"setup {args.setup} needs worked examples, and {args.set} has no "
                             f"'{EXAMPLES_HEADING}' table")
    schema = schema_for(field)
    runs = 3 if args.setup == "D" else 1
    if runs > 1:
        temperature = 0.7  # three readings must be free to differ
    options = {"temperature": temperature, "num_ctx": config.num_ctx, "num_predict": longest}

    print(f"setup {args.setup}: {model}, {len(rows)} notes, {runs} reading(s) each", flush=True)
    started = time.monotonic()
    readings = {}
    for number, row in enumerate(rows, start=1):
        attempts = [
            read_note(chat, config.host, model, row.note, today, examples=examples, think=think,
                      options=options, keep_alive=keep_alive, timeout=config.timeout_seconds, rules=rules,
                      schema=schema)
            for _ in range(runs)
        ]
        reading = vote(attempts) if runs > 1 else attempts[0]
        readings[row.id] = reading
        print(f"  {number}/{len(rows)} {row.id} -> {_fmt(reading.promises)}"
              f"{' (error)' if reading.error else ''} {reading.stats.get('total_s', '')}s", flush=True)
    seconds = time.monotonic() - started

    result = score(rows, readings, config.founder_name)
    text = report(args.setup + (f" (base {args.base})" if args.setup == "D" else ""), model, rows, readings,
                  result, seconds, today)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"commitments-{args.setup}-{datetime.now():%Y%m%d-%H%M}.md"
    path.write_text(text, encoding="utf-8")
    raw = path.with_suffix(".jsonl")
    with raw.open("w", encoding="utf-8") as handle:
        for row in rows:
            r = readings[row.id]
            handle.write(json.dumps({"id": row.id, "raw": r.raw, "error": r.error, "stats": r.stats}) + "\n")
    print()
    print("\n".join(passes(result, len(rows) >= 50)))
    print(f"\nwritten: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
