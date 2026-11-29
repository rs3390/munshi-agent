"""python3 -m munshi check-brain [path]: does this folder meet BRAIN.md?

One check for each row of the "Required" table in BRAIN.md, then the format of
every line in the queue. It prints what is missing in plain words, with the
command that fixes it where there is one. Exit code 0 only when all pass.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .config import Config, ConfigError, load_config
from .gitrun import GitError, run_git
from .guard import (
    _ENTRY,
    _REQUEST_LINE,
    ALLOWED_BRANCH,
    CAPTURES_DIR,
    QUEUE_HEADING,
    REMOTE,
    REQUESTS_FILE,
)


@dataclass
class Result:
    what: str            # the check, in a few words
    problem: str = ""    # empty when it passed
    fix: str = ""        # a command or a sentence, when there is one

    @property
    def ok(self) -> bool:
        return not self.problem


class _Brain:
    """The folder under test, and the questions the checks ask of it."""

    def __init__(self, path: Path, rulebook: str, git: Callable[..., str]):
        self.path = path
        self.rulebook = rulebook
        self._git = git

    @property
    def is_repo(self) -> bool:
        return (self.path / ".git").exists()

    def git(self, *args: str) -> Optional[str]:
        """What git printed, or None if it failed."""
        try:
            return self._git(self.path, *args).strip()
        except GitError:
            return None


def _repository(b: _Brain) -> Result:
    what = f"a git repository with a remote named {REMOTE}"
    if not b.is_repo:
        return Result(what, f"{b.path} is not a git repository.", f"cd {b.path} && git init")
    if not b.git("remote", "get-url", REMOTE):
        return Result(what, f"the repository has no remote named {REMOTE}.",
                      f"git -C {b.path} remote add {REMOTE} <address of your remote>")
    return Result(what)


def _main_branch(b: _Brain) -> Result:
    what = "a branch main"
    if not b.is_repo:
        return Result(what, "skipped: this is not a git repository.")
    if b.git("rev-parse", "--verify", "-q", "refs/heads/main") or b.git("rev-parse", "--verify", "-q", f"refs/remotes/{REMOTE}/main"):
        return Result(what)
    return Result(what, "there is no branch named main.", f"git -C {b.path} branch main")


def _agent_branch(b: _Brain) -> Result:
    what = f"the branch {ALLOWED_BRANCH}, checked out"
    if not b.is_repo:
        return Result(what, "skipped: this is not a git repository.")
    current = b.git("symbolic-ref", "--short", "-q", "HEAD")
    if current == ALLOWED_BRANCH:
        return Result(what)
    if b.git("rev-parse", "--verify", "-q", f"refs/heads/{ALLOWED_BRANCH}"):
        return Result(what, f"the folder is on '{current}'. The agent only writes on '{ALLOWED_BRANCH}'.",
                      f"git -C {b.path} checkout {ALLOWED_BRANCH}")
    return Result(what, f"there is no branch named {ALLOWED_BRANCH}. The agent only writes on it.",
                  f"git -C {b.path} checkout -b {ALLOWED_BRANCH}")


def _identity(b: _Brain) -> Result:
    what = "a git name and email for the agent's commits"
    if not b.is_repo:
        return Result(what, "skipped: this is not a git repository.")
    missing = [key for key in ("user.name", "user.email") if not b.git("config", key)]
    if not missing:
        return Result(what)
    return Result(what, f"git has no {' or '.join(missing)} here.",
                  f'git -C {b.path} config user.name "Bob" && git -C {b.path} config user.email "bob@agent.invalid"')


def _gitignore(b: _Brain) -> Result:
    what = "a .gitignore that ignores inbox/"
    if not b.is_repo:
        return Result(what, "skipped: this is not a git repository.")
    # A name shaped like a real capture, and the folder itself: a rule that
    # matched only some names would pass a check on one stand-in.
    names = (f"{CAPTURES_DIR}/2026-01-01-0000.md", f"{CAPTURES_DIR}/2026-01-01-0000-2.md")
    if all(b.git("check-ignore", "-q", name) is not None for name in names):
        return Result(what)
    return Result(what, "git does not ignore inbox/, so the agent would refuse to save a capture.",
                  f"echo 'inbox/' >> {b.path}/.gitignore")


def _rulebook(b: _Brain) -> Result:
    what = f"{b.rulebook}, not empty"
    target = b.path / b.rulebook
    if not target.is_file():
        return Result(what, f"{b.rulebook} is missing. It is the rulebook the model is given first.",
                      "copy agent/AGENT_INSTRUCTIONS.md from starter-brain/ and edit it")
    if not target.read_text(encoding="utf-8", errors="replace").strip():
        return Result(what, f"{b.rulebook} is empty.", "write your rules in it, or copy the starter's")
    return Result(what)


def _queue_file(b: _Brain) -> Result:
    what = REQUESTS_FILE
    target = b.path / REQUESTS_FILE
    if target.is_symlink() or not target.is_file():
        return Result(what, f"{REQUESTS_FILE} is missing, or is not a plain file. It is the agent's queue.",
                      f"printf '# Requests\\n\\n{QUEUE_HEADING}\\n\\n' > {target}")
    return Result(what)


# One entry for each row of the Required table in BRAIN.md: the start of the
# row's text there, and the check. tests/test_brain_tools.py keeps the two in step.
REQUIRED = (
    ("A git repository with a remote named `origin`", _repository),
    ("A branch `main`", _main_branch),
    ("A branch `agent`, checked out in the agent's clone", _agent_branch),
    ("A git name and email set in the clone", _identity),
    ("A `.gitignore` that ignores `inbox/`", _gitignore),
    ("`agent/AGENT_INSTRUCTIONS.md`, not empty", _rulebook),
    ("`agent/requests.md`", _queue_file),
)


def queue_problems(text: str) -> list:
    """What is wrong with the queue lines in text, one plain sentence each. [] if all is well."""
    problems = []
    lines = text.splitlines()
    if QUEUE_HEADING not in lines:
        return [f"there is no '{QUEUE_HEADING}' heading. The queue lines go under it, and syncing needs it."]
    seen: dict = {}
    start = lines.index(QUEUE_HEADING)
    for number, line in enumerate(lines[start + 1:], start=start + 2):
        if not line.strip():
            continue
        entry = _ENTRY.fullmatch(line)
        well_formed = bool(_REQUEST_LINE.fullmatch(line)) if line.startswith("- [ ]") else (
            line.startswith("- [x]") and entry is not None
        )
        if not well_formed or entry is None:
            problems.append(f"line {number} is not a queue line: {line[:70]}")
        elif entry.group(1) in seen:
            problems.append(f"line {number} repeats line {seen[entry.group(1)]}; the same queue line may not appear twice")
        else:
            seen[entry.group(1)] = number
    return problems


def _queue_format(b: _Brain) -> Result:
    what = "every line in the queue is well formed"
    target = b.path / REQUESTS_FILE
    if target.is_symlink() or not target.is_file():
        return Result(what, "skipped: there is no queue file.")
    problems = queue_problems(target.read_text(encoding="utf-8", errors="replace"))
    if not problems:
        return Result(what)
    shown = problems[:5] + ([f"... and {len(problems) - 5} more"] if len(problems) > 5 else [])
    return Result(what, f"in {REQUESTS_FILE}: " + "; ".join(shown),
                  "A queue line looks like: - [ ] 2026-11-21 10:15 | reminder | inbox/captures/2026-11-21-1015.md | due: -")


def check_brain(path, rulebook: str = Config.rulebook, git: Callable[..., str] = run_git) -> list:
    """Run every check. Returns a list of Result, the Required rows first, then the queue format."""
    path = Path(path).expanduser().absolute()
    if not path.is_dir():
        return [Result("a brain folder", f"there is no folder at {path}.", f"python3 -m munshi init {path}")]
    brain = _Brain(path, rulebook, git)
    results = [check(brain) for _, check in REQUIRED]
    results.append(_queue_format(brain))
    return results


def report(path, results: list) -> str:
    failed = [r for r in results if not r.ok]
    if not failed:
        return f"{path} meets BRAIN.md: {len(results)} checks passed."
    lines = [f"{path} is missing {len(failed)} of {len(results)} things:"]
    for r in failed:
        lines.append(f"- {r.what}: {r.problem}")
        if r.fix:
            lines.append(f"    Fix: {r.fix}")
    return "\n".join(lines)


def main(argv: list) -> int:
    if len(argv) > 1 or (argv and argv[0].startswith("-")):
        print("usage: python3 -m munshi check-brain [path]   (default: the brain path in config.ini)")
        return 2
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    path = Path(argv[0] if argv else cfg.brain_path).expanduser().absolute()
    results = check_brain(path, rulebook=cfg.rulebook)
    print(report(path, results))
    return 0 if all(r.ok for r in results) else 1
