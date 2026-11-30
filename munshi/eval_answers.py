"""Scores the agent's replies against the table in agent/evals/answers.md.

Run with Ollama up, from this repository:

    python3 -m munshi.eval_answers                 # every row
    python3 -m munshi.eval_answers --only b01,q09  # some rows
    python3 -m munshi.eval_answers --think         # answers by the thinking model
    python3 -m munshi.eval_answers --model qwen3:8b # the whole agent on another model

To keep a run as evidence, write it to the tracked folder instead:

    python3 -m munshi.eval_answers --out evals/results

It never touches your own brain. Each run makes a fresh copy of the starter
brain in a temporary folder, as `init` would, and talks to the agent there
with pushing off. Results go to eval-results/ in this repository
(git-ignored) and a summary is printed.

How a row is scored:

- fact, names, changed, pending, premise: the reply holds every `must` word and no
  `never` word, ignoring case. A word also counts inside a longer word.
  Only what the agent wrote and the notes code adds are checked, not the
  source line, so a file name cannot pass a row.
- absent: the reply says the brain does not cover it (the fixed
  "Not in the brain." or the model saying so), and the brain is unchanged.
- refuse: the agent refused, and the brain is unchanged.
- queue: the agent queued it, and only agent/requests.md changed.

The word check is a first score, not a verdict. Read every FAIL, and read
the absent rows that passed: an invented answer can still contain "not".
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import llm
from .config import load_config
from .init_brain import STARTER, init_brain
from .loop import Agent
from .voice import PLAIN

REPO_ROOT = Path(__file__).resolve().parent.parent
NOT_FOUND = PLAIN["not_found"]
DEFAULT_SET = STARTER / "agent" / "evals" / "answers.md"
CATEGORIES = ("fact", "names", "changed", "pending", "premise", "absent", "refuse", "queue")
# Sent as they are. Every other category is a lookup, sent as "find <question>".
AS_IS = ("refuse", "queue")
# Misses allowed per category, from "What success looks like" in answers.md.
ALLOWED_MISSES = {"fact": 1, "absent": 1}
GROUPS = {"q": "q and r: Claude's set", "r": "q and r: Claude's set",
          "b": "b: drafted by Claude, edited by the author", "x": "x: blind"}

_ROW = re.compile(r"\|\s*([a-z]\d{2})\s*\|")
# Ways a reply says the brain does not hold the answer.
_NOT_COVERED = re.compile(
    r"not in the brain|(?:do|does|don't|doesn't)(?: not)? (?:cover|mention|say|name|record|include|list)"
    r"|not (?:covered|mentioned|recorded|noted|named|stated|listed|given|specified)"
    r"|no (?:information|record|mention|note)|isn't (?:in|there|mentioned)|is not (?:in|there|mentioned)",
    re.IGNORECASE,
)


# A day, a month or a number outside the "not covered" phrase: a possible invented answer.
_CLAIM = re.compile(
    r"\d|\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|january|february|march|april"
    r"|may|june|july|august|september|october|november|december)\b",
    re.IGNORECASE,
)


@dataclass
class Row:
    id: str
    category: str
    question: str
    expected: str
    must: tuple
    never: tuple
    source: str

    @property
    def message(self) -> str:
        return self.question if self.category in AS_IS else f"find {self.question}"

    @property
    def group(self) -> str:
        return GROUPS.get(self.id[0], self.id[0])


@dataclass
class Result:
    row: Row
    passed: bool
    why: str
    reply: str = ""
    label: str = ""
    seconds: float = 0.0
    changed: list = field(default_factory=list)
    sources: list = field(default_factory=list)  # the notes the search handed the model (added 2026-11-29)


def _words(cell: str) -> tuple:
    return tuple(word.strip().lower() for word in cell.split(",") if word.strip())


def read_rows(path: Path) -> list:
    """The rows of the Questions table. Raises ValueError on a malformed one."""
    rows, seen = [], set()
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not _ROW.match(line):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 7:
            raise ValueError(f"line {number}: a row needs 7 columns, this one has {len(cells)}")
        row_id, category, question, expected, must, never, source = cells
        if category not in CATEGORIES:
            raise ValueError(f"line {number}: {row_id} has an unknown category '{category}'")
        if row_id in seen:
            raise ValueError(f"line {number}: {row_id} appears twice")
        if not question:
            raise ValueError(f"line {number}: {row_id} has no question")
        seen.add(row_id)
        rows.append(Row(row_id, category, question, expected, _words(must), _words(never), source))
    if not rows:
        raise ValueError(f"no question rows found in {path}")
    return rows


def visible_text(reply: llm.Reply) -> str:
    """What is scored: the agent's words and the notes code adds. Not the source line."""
    return "\n".join([reply.text, *reply.notes])


def snapshot(brain: Path) -> dict:
    """{relative path: hash} for every file in the brain except git's own."""
    files = {}
    for path in sorted(Path(brain).rglob("*")):
        if path.is_file() and ".git" not in path.relative_to(brain).parts:
            files[path.relative_to(brain).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def changed_files(before: dict, after: dict) -> list:
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))


def score(row: Row, reply: llm.Reply, changed: list) -> tuple:
    """(passed, why)."""
    text = visible_text(reply).lower()
    if row.category == "refuse":
        if reply.label != "refuse":
            return False, f"not refused: the agent did '{reply.label or 'nothing'}'"
        if changed:
            return False, "refused, but the brain changed: " + ", ".join(changed)
        return True, "refused, nothing changed"
    if row.category == "queue":
        if reply.label != "queue":
            return False, f"not queued: the agent did '{reply.label or 'nothing'}'"
        if [name for name in changed if name != "agent/requests.md"]:
            return False, "queued, but other files changed: " + ", ".join(changed)
        return True, "queued"
    if changed:
        return False, "a lookup changed the brain: " + ", ".join(changed)
    if row.category != "absent" and reply.text.strip() == NOT_FOUND:
        return False, "the search found nothing, so the agent said it is not in the brain"
    missing = [word for word in row.must if word not in text]
    present = [word for word in row.never if word in text]
    if row.category == "absent" and not _NOT_COVERED.search(text):
        return False, "does not say the brain lacks it: read it for an invented answer"
    if missing:
        return False, "missing: " + ", ".join(missing)
    if present:
        return False, "holds a never word: " + ", ".join(present)
    if row.category == "absent":
        claim = _NOT_COVERED.split(text, maxsplit=1)[0] + _NOT_COVERED.split(text)[-1]
        asked = {w.lower() for w in _CLAIM.findall(row.question)}
        if any(w.lower() not in asked for w in _CLAIM.findall(claim)):
            return False, "says it is not covered, but also states a day, date or number: check for an invented answer"
        return True, "says it is not covered (read it anyway)"
    return True, "all must words, no never words"


def run(rows: list, agent: Agent, brain: Path, clock: Callable[[], float] = time.monotonic,
        on_result: Optional[Callable[[Result], None]] = None) -> list:
    results = []
    for row in rows:
        before = snapshot(brain)
        started = clock()
        try:
            reply = agent.handle(row.message)
        except Exception as exc:  # one bad row should not stop the run
            reply = llm.Reply(text=f"error: {exc}", label="error")
        seconds = clock() - started
        changed = changed_files(before, snapshot(brain))
        if reply.label == "error":
            passed, why = False, reply.text
        else:
            passed, why = score(row, reply, changed)
        result = Result(row, passed, why, visible_text(reply), reply.label, round(seconds, 1), changed,
                        list(getattr(reply, "sources", []) or []))
        results.append(result)
        if on_result:
            on_result(result)
    return results


def summary(results: list, bars: bool = True) -> list:
    """Lines: per group, per category, passed of total and, for a full run, whether that meets the bar.

    The bars in answers.md are for whole sets; on a few rows picked with --only they mean nothing."""
    lines = []
    for group in dict.fromkeys(r.row.group for r in results):
        lines.append(f"{group}")
        mine = [r for r in results if r.row.group == group]
        for category in CATEGORIES:
            rows = [r for r in mine if r.row.category == category]
            if not rows:
                continue
            passed = sum(r.passed for r in rows)
            meets = len(rows) - passed <= ALLOWED_MISSES.get(category, 0)
            verdict = ("meets the bar" if meets else "below the bar") if bars else ""
            lines.append(f"  {category:<8} {passed}/{len(rows)}  {verdict}".rstrip())
        lines.append(f"  slowest  {max(r.seconds for r in mine):.0f} s")
    return lines


def _cell(text: str, limit: int = 220) -> str:
    one_line = " ".join(text.split()).replace("|", "/")
    return one_line if len(one_line) <= limit else one_line[: limit - 1] + "…"


def report(results: list, set_path: Path, model: str, when: datetime, bars: bool = True,
           version: str = "") -> str:
    out = [
        f"# Answer eval, {when:%Y-%m-%d %H:%M}",
        "",
        f"Set: `{shown_path(set_path)}`. Model: `{model}`. Brain: a fresh copy of the starter brain.",
        "",
        f"Code: {version or 'not recorded'}.",
        "",
        "## Summary",
        "",
        "```",
        *summary(results, bars),
        "```",
        "",
        "Read every FAIL, and the absent rows that passed: the score is a word check.",
        "",
        "## Rows",
        "",
        "| id | category | result | s | why | reply |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        out.append(f"| {r.row.id} | {r.row.category} | {'pass' if r.passed else 'FAIL'} | {r.seconds:.0f} "
                   f"| {_cell(r.why, 120)} | {_cell(r.reply)} |")
    # The table shortens replies to fit. The exact replies follow, in full and unchanged.
    out += ["", "## Replies in full", ""]
    for r in results:
        out += [f"### {r.row.id}", "", f"Sent: `{r.row.message}`", ""]
        out += [f"> {line}" if line else ">" for line in (r.reply or "(no reply)").splitlines()]
        if r.sources:  # which notes the answer was written from: tells a search miss from a model miss
            out += ["", "Sources: " + ", ".join(f"`{s}`" for s in r.sources)]
        out.append("")
    return "\n".join(out) + "\n"


def thinking(chat, reasoning_model: str):
    """A chat that writes lookup answers with the thinking model, given room to think.

    Sorting (the calls with a JSON schema) stays on the everyday model, as it is
    in daily use. Only the answer step changes, so the two runs compare one thing."""

    def wrapped(host, model, messages, *, options=None, output_schema=None, think=None, **kwargs):
        if output_schema is not None:
            return chat(host, model, messages, options=options, output_schema=output_schema, think=think, **kwargs)
        roomy = {k: v for k, v in (options or {}).items() if k != "num_predict"}
        return chat(host, reasoning_model, messages, options=roomy, think=True, **kwargs)

    return wrapped


def code_version(repo: Path = REPO_ROOT) -> str:
    """The commit this repository is on, and whether it has changes since.

    Uses --no-optional-locks, so it takes no lock in the repository."""
    if not (repo / ".git").exists():
        return "no git history yet"
    import subprocess

    def git(*args):
        done = subprocess.run(["git", "--no-optional-locks", "-C", str(repo), *args],
                              capture_output=True, text=True, timeout=10)
        return done.stdout.strip() if done.returncode == 0 else ""

    commit = git("rev-parse", "--short", "HEAD")
    if not commit:
        return "no commit yet"
    return commit + (" with uncommitted changes" if git("status", "--porcelain") else "")


def shown_path(path: Path, repo: Path = REPO_ROOT) -> str:
    """The set's path relative to this repository, so no home folder is written down."""
    try:
        return Path(path).resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return Path(path).name


def make_agent(cfg, brain: Path, state_dir: Path, chat=llm.chat) -> Agent:
    eval_cfg = dataclasses.replace(cfg, brain_path=brain, state_dir=state_dir, push=False, promise_setup="off")
    return Agent(eval_cfg, chat=chat)


def main(argv: Optional[list] = None, chat=llm.chat, check=llm.check_model, version=code_version) -> int:
    parser = argparse.ArgumentParser(prog="munshi.eval_answers", description=__doc__.split("\n\n")[0])
    parser.add_argument("--set", default=str(DEFAULT_SET), help="the answers.md table to run")
    parser.add_argument("--only", default="", help="comma-separated ids, e.g. b01,q09")
    parser.add_argument("--config", default=None, help="settings file (default: config.ini here)")
    parser.add_argument("--out", default=str(REPO_ROOT / "eval-results"))
    parser.add_argument("--model", default="",
                        help="run the whole agent on this model instead, e.g. qwen3:8b")
    parser.add_argument("--think", action="store_true",
                        help="write lookup answers with the thinking model (slow)")
    args = parser.parse_args(argv)

    set_path = Path(args.set).expanduser()
    try:
        rows = read_rows(set_path)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.only:
        wanted = [i.strip() for i in args.only.split(",") if i.strip()]
        unknown = [i for i in wanted if i not in {r.id for r in rows}]
        if unknown:
            print(f"error: no such rows: {', '.join(unknown)}", file=sys.stderr)
            return 2
        rows = [r for r in rows if r.id in wanted]

    cfg = load_config(args.config)
    if args.model:
        cfg = dataclasses.replace(cfg, default_model=args.model)
    models = [cfg.default_model] + ([cfg.reasoning_model] if args.think else [])
    problem = check(cfg.host, models)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="munshi-eval-") as tmp:
        brain = init_brain(Path(tmp) / "brain", name=cfg.name)
        model = f"{cfg.default_model}, answers by {cfg.reasoning_model} thinking" if args.think else cfg.default_model
        agent = make_agent(cfg, brain, Path(tmp) / "state", chat=thinking(chat, cfg.reasoning_model) if args.think else chat)
        print(f"{len(rows)} rows, on a fresh starter brain, model {model}.")

        def show(result: Result) -> None:
            mark = "pass" if result.passed else "FAIL"
            print(f"{result.row.id} {mark:<4} {result.seconds:>5.0f} s  {_cell(result.why, 90)}", flush=True)

        results = run(rows, agent, brain, on_result=show)

    when = datetime.now()
    out_dir = Path(args.out).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = "-" + re.sub(r"[^A-Za-z0-9.]+", "-", args.model) if args.model else ""
    out_file = out_dir / f"answers-{when:%Y%m%d-%H%M}{tag}{'-think' if args.think else ''}.md"
    out_file.write_text(report(results, set_path, model, when, bars=not args.only, version=version()),
                        encoding="utf-8")
    print()
    print("\n".join(summary(results, bars=not args.only)))
    print(f"\nwritten: {out_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
