"""The write guard: the only code in the agent that changes the brain.

Everything the agent writes goes through this file. It allows five things
and nothing else:

  1. Append one well-formed line to agent/requests.md.
  2. Tick one open task, reminder, private or capture line in
     agent/requests.md, when the founder has said so on Signal. The line is
     kept; only its box changes and one of three fixed endings is added:
     he did it, he dropped it, or he replaced it with a line added after it.
     Added 2026-11-13; captures, "dropped" and "replaced" added 2026-11-22.
  3. Create one new file in inbox/captures/ (which must be git-ignored).
  4. Commit agent/requests.md, and only if every change is an added line or
     a tick as in 2.
  5. Push the branch "agent" to the branch "agent" on origin.

Bringing the founder's main into agent is a merge, not a write of the agent's
own. When the merge stops on agent/requests.md alone, `merge_queue` settles
it line by line (added 2026-11-22): a line ticked on either side stays
ticked, every added line is kept, and anything else still stops the sync.

The limits are constants in this file, not settings, so that no config file
and no model output can widen them.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from .gitrun import GitError, run_git

ALLOWED_BRANCH = "agent"
REMOTE = "origin"
REQUESTS_FILE = "agent/requests.md"
CAPTURES_DIR = "inbox/captures"

LINE_TYPES = ("capture", "reminder", "task", "skill", "private")
_CAPTURE_NAME = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}(-\d{1,3})?\.md")
_REQUEST_LINE = re.compile(
    r"- \[ \] \d{4}-\d{2}-\d{2} \d{2}:\d{2} \| (?:%s) \| [^|\r\n]{1,300} \| "
    r"due: (?:\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?|-)"
    % "|".join(LINE_TYPES)
)
# Only these may be ticked by the agent, and only on the founder's word.
# Skills are designed in a session, never ticked here. Captures became
# tickable 2026-11-22 so he can see, edit and clear his notes on Signal.
TICKABLE = ("task", "reminder", "private", "capture")
DONE_ENDING = " | done {day} -> no change (founder marked done)"
DROPPED_ENDING = " | done {day} -> dropped (founder)"
REPLACED_ENDING = " | done {day} -> replaced by {pointer}"
# What a "replaced" line points to: the new capture file, or the new task line.
_POINTER = r"(?:inbox/captures/\d{4}-\d{2}-\d{2}-\d{4}(?:-\d{1,3})?\.md|task added \d{4}-\d{2}-\d{2} \d{2}:\d{2})"
_TICKED_ENDING = re.compile(
    r" \| done \d{4}-\d{2}-\d{2} -> (?:no change \(founder marked done\)|dropped \(founder\)|replaced by %s)" % _POINTER
)
OUTCOMES = ("done", "dropped", "replaced")
_COMMIT_MESSAGE = re.compile(r"[A-Za-z0-9 :+,.()\-]{1,80}")


class GuardError(RuntimeError):
    """A write was refused."""


def line_kind(line: str) -> str:
    """The type field of a queue line, or ''."""
    parts = line.split(" | ")
    return parts[1] if len(parts) >= 4 else ""


def ticked(line: str, day, outcome: str = "done", pointer: str = "") -> str:
    """The ticked form of an open line: done, dropped, or replaced by pointer."""
    if outcome == "dropped":
        ending = DROPPED_ENDING.format(day=day.isoformat())
    elif outcome == "replaced":
        ending = REPLACED_ENDING.format(day=day.isoformat(), pointer=pointer)
    else:
        ending = DONE_ENDING.format(day=day.isoformat())
    return "- [x]" + line[len("- [ ]"):] + ending


def is_tick_of(old: str, new: str) -> bool:
    """True if new is old with its box ticked and the fixed ending added, nothing else."""
    if not _REQUEST_LINE.fullmatch(old) or line_kind(old) not in TICKABLE:
        return False
    head = "- [x]" + old[len("- [ ]"):]
    return new.startswith(head) and bool(_TICKED_ENDING.fullmatch(new[len(head):]))


def only_appends_and_ticks(old_text: str, new_text: str) -> str:
    """'' if new_text is old_text with lines added at the end and allowed ticks; else why not."""
    old, new = old_text.splitlines(), new_text.splitlines()
    if len(new) < len(old):
        return "lines were removed"
    for number, (before, after) in enumerate(zip(old, new), start=1):
        if before != after and not is_tick_of(before, after):
            return f"line {number} was changed in a way the agent may not"
    for after in new[len(old):]:
        if after.strip() and not _REQUEST_LINE.fullmatch(after) and not _is_ticked_new_line(after):
            return "an added line is not a well-formed queue line"
    return ""


def _is_ticked_new_line(line: str) -> bool:
    """A line added and ticked before the two were committed: a reminder made and done between syncs."""
    if not line.startswith("- [x] "):
        return False
    match = _TICKED_ENDING.search(line)
    if not match or match.end() != len(line):
        return False
    return is_tick_of("- [ ]" + line[len("- [x]"):match.start()], line)


# --- merging the queue file -------------------------------------------------------

_ENTRY = re.compile(
    r"- \[[ x]\] (\d{4}-\d{2}-\d{2} \d{2}:\d{2} \| \w+ \| [^|\r\n]+ \| due: [^|\r\n]+?)(?: \| done .*)?"
)
QUEUE_HEADING = "## Queue"


def _split_queue(text: str) -> tuple:
    """(header lines through the Queue heading, [(key, line)]) or raises ValueError."""
    lines = text.splitlines()
    if QUEUE_HEADING not in lines:
        raise ValueError("no Queue heading")
    at = lines.index(QUEUE_HEADING)
    entries, seen = [], set()
    for line in lines[at + 1:]:
        if not line.strip():
            continue
        match = _ENTRY.fullmatch(line)
        if not match:
            raise ValueError(f"a line in the queue is not a queue line: {line[:60]}")
        key = match.group(1)
        if key in seen:
            raise ValueError("the same queue line appears twice")
        seen.add(key)
        entries.append((key, line))
    return lines[: at + 1], entries


def _pick(*versions: str) -> str:
    """The first ticked version, else the first."""
    return next((v for v in versions if v.startswith("- [x] ")), versions[0])


def merge_queue(base: str, ours: str, theirs: str) -> tuple:
    """(merged text, '') or ('', why not): the queue file as both branches left it.

    ours is agent, theirs is main. Main is trusted for the text above the queue.
    In the queue:
      - a line ticked on either side is ticked; if both ticked it, main's tick stands;
      - lines added on main come next, then lines added on agent, each in its own order;
      - a line removed, or changed other than by a tick, stops the merge.
    The result must also pass the commit check against main, as any Pi commit would.
    """
    try:
        (head_b, base_e), (head_o, ours_e), (head_t, theirs_e) = map(_split_queue, (base, ours, theirs))
    except ValueError as exc:
        return "", str(exc)
    if head_o != head_b and head_o != head_t:
        return "", "the text above the queue was changed on agent"
    ours_d, theirs_d = dict(ours_e), dict(theirs_e)
    merged = []
    for key, line in base_e:
        if key not in ours_d or key not in theirs_d:
            return "", "a queue line was removed"
        for side in (ours_d[key], theirs_d[key]):
            if side != line and not side.startswith("- [x] "):
                return "", "a queue line was changed other than by a tick"
        merged.append(_pick(theirs_d[key], ours_d[key], line))
    base_keys = {key for key, _ in base_e}
    added = [_pick(line, ours_d.get(key, line)) for key, line in theirs_e if key not in base_keys]
    added += [line for key, line in ours_e if key not in base_keys and key not in theirs_d]
    text = "\n".join(head_t + [""] + merged + added) + "\n"
    problem = only_appends_and_ticks(theirs, text)
    if problem:
        return "", f"the merged queue would not pass the commit check ({problem})"
    return text, ""


class WriteGuard:
    def __init__(self, brain: Path, git: Callable[..., str] = run_git):
        self.brain = Path(brain).expanduser()
        self._git = git

    # --- checks ----------------------------------------------------------

    def root(self) -> Path:
        root = self.brain.resolve()
        if not (root / ".git").exists():
            raise GuardError(f"{root} is not a git clone of the brain")
        return root

    def branch(self) -> str:
        try:
            return self._git(self.root(), "rev-parse", "--abbrev-ref", "HEAD").strip()
        except GitError as exc:
            raise GuardError(str(exc)) from exc

    def require_branch(self) -> None:
        branch = self.branch()
        if branch != ALLOWED_BRANCH:
            raise GuardError(
                f"the brain clone is on branch '{branch}'; the agent only writes on '{ALLOWED_BRANCH}'"
            )

    def _require_ignored(self, root: Path, relative: str) -> None:
        """Captures are raw material. Refuse to write one where git would track it.

        Asks git about the capture's own path, not a stand-in name: a .gitignore
        that matched only some names would otherwise let the rest be tracked.
        (A stand-in was checked until 2026-11-28; an outside review found it.)"""
        try:
            self._git(root, "check-ignore", "-q", relative)
        except GitError as exc:
            raise GuardError(
                f"{relative} is not git-ignored in this clone; refusing to save a capture"
            ) from exc

    # --- the four permitted writes ---------------------------------------

    def append_request(self, line: str) -> None:
        """Add one line to the end of the queue file."""
        if not _REQUEST_LINE.fullmatch(line):
            raise GuardError("refused: not a well-formed queue line")
        root = self.root()
        self.require_branch()
        target = root / REQUESTS_FILE
        if target.is_symlink() or target.resolve() != root / REQUESTS_FILE:
            raise GuardError(f"refused: {REQUESTS_FILE} is not a plain file inside the brain")
        if not target.is_file():
            raise GuardError(f"refused: {REQUESTS_FILE} does not exist")

        needs_newline = False
        with open(target, "rb") as existing:
            existing.seek(0, os.SEEK_END)
            if existing.tell() > 0:
                existing.seek(-1, os.SEEK_END)
                needs_newline = existing.read(1) != b"\n"

        flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(target, flags)  # no O_CREAT: the file must already exist
        try:
            os.write(fd, (("\n" if needs_newline else "") + line + "\n").encode("utf-8"))
        finally:
            os.close(fd)

    def tick_request(self, line: str, day, outcome: str = "done", pointer: str = "") -> None:
        """Tick one open line as the founder said: done, dropped, or replaced. Refuses anything else."""
        if outcome not in OUTCOMES:
            raise GuardError(f"refused: a tick is {', '.join(OUTCOMES)}, not {outcome!r}")
        if outcome == "replaced" and not re.fullmatch(_POINTER, pointer):
            raise GuardError("refused: a replaced line must point to its new capture or task line")
        if not _REQUEST_LINE.fullmatch(line):
            raise GuardError("refused: not an open queue line")
        if line_kind(line) not in TICKABLE:
            raise GuardError(f"refused: only {', '.join(TICKABLE)} lines may be ticked")
        root = self.root()
        self.require_branch()
        target = root / REQUESTS_FILE
        if target.is_symlink() or target.resolve() != root / REQUESTS_FILE or not target.is_file():
            raise GuardError(f"refused: {REQUESTS_FILE} is not a plain file inside the brain")
        text = target.read_text(encoding="utf-8")
        lines = text.splitlines()
        matches = [i for i, existing in enumerate(lines) if existing == line]
        if len(matches) != 1:
            raise GuardError("refused: that line is not in the queue exactly once")
        lines[matches[0]] = ticked(line, day, outcome, pointer)
        updated = "\n".join(lines) + ("\n" if text.endswith("\n") else "")
        if only_appends_and_ticks(text, updated):  # belt and braces
            raise GuardError("refused: the tick would change more than one box")
        temp = target.with_name(".requests.md.tick")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(temp, flags, 0o644)
        except FileExistsError:
            temp.unlink()  # left by a crash mid-tick; it is never tracked
            fd = os.open(temp, flags, 0o644)
        try:
            os.write(fd, updated.encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(temp, target)

    def create_capture(self, name: str, text: str) -> str:
        """Create a new capture file. Never overwrites. Returns its path in the brain."""
        if not _CAPTURE_NAME.fullmatch(name):
            raise GuardError("refused: not a valid capture file name")
        root = self.root()
        # Refuse before any write: on another branch nothing may be saved at all.
        self.require_branch()
        self._require_ignored(root, f"{CAPTURES_DIR}/{name}")

        folder = root
        for part in CAPTURES_DIR.split("/"):
            folder = folder / part
            if folder.is_symlink():
                raise GuardError(f"refused: {part}/ is a link, not a folder")
            folder.mkdir(mode=0o700, exist_ok=True)
        if folder.resolve() != root / CAPTURES_DIR:
            raise GuardError("refused: the captures folder is not inside the brain")

        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(folder / name, flags, 0o600)
        except FileExistsError as exc:
            raise GuardError(f"refused: {name} already exists") from exc
        try:
            os.write(fd, text.encode("utf-8"))
        finally:
            os.close(fd)
        return f"{CAPTURES_DIR}/{name}"

    def commit_requests(self, message: str) -> bool:
        """Commit the queue file. Returns False when there is nothing to commit."""
        if not _COMMIT_MESSAGE.fullmatch(message):
            raise GuardError("refused: commit message has unexpected characters")
        root = self.root()
        self.require_branch()
        try:
            self._git(root, "add", "--", REQUESTS_FILE)
            staged = self._git(root, "diff", "--cached", "--name-only").split()
            if not staged:
                return False
            if staged != [REQUESTS_FILE]:
                others = ", ".join(name for name in staged if name != REQUESTS_FILE)
                raise GuardError(f"refused to commit: other files are staged ({others})")
            before = self._git(root, "show", f"HEAD:{REQUESTS_FILE}")
            after = (root / REQUESTS_FILE).read_text(encoding="utf-8")
            problem = only_appends_and_ticks(before, after)
            if problem:
                self._git(root, "reset", "-q", "--", REQUESTS_FILE)
                raise GuardError(
                    f"refused to commit: in {REQUESTS_FILE}, {problem}; "
                    "the agent may only add lines and tick ones the founder marked done"
                )
            self._git(root, "commit", "-q", "-m", message, "--", REQUESTS_FILE)
        except GitError as exc:
            raise GuardError(str(exc)) from exc
        return True

    def push(self) -> None:
        """Push agent to agent. There is no way to name another branch, or to force."""
        root = self.root()
        self.require_branch()
        try:
            self._git(root, "push", "-q", REMOTE, f"{ALLOWED_BRANCH}:{ALLOWED_BRANCH}")
        except GitError as exc:
            raise GuardError(str(exc)) from exc

    def merge_main(self) -> bool:
        """Bring the founder's main into agent, so the agent sees new notes and rules.
        Returns True when the queue file had to be merged line by line.

        This writes nothing of the agent's own. If the two branches disagree,
        the merge is undone and reported; the agent never resolves a conflict.
        """
        root = self.root()
        self.require_branch()
        try:
            self._git(root, "fetch", "-q", REMOTE, "main")
        except GitError as exc:
            raise GuardError(str(exc)) from exc
        try:
            self._git(root, "merge", "-q", "--no-edit", f"{REMOTE}/main")
        except GitError as exc:
            if self._settle_queue_conflict(root):
                return True
            try:
                self._git(root, "merge", "--abort")
            except GitError:
                pass
            raise GuardError(
                "main and agent disagree and could not be merged automatically; "
                "nothing was changed. Merge agent into main yourself first."
            ) from exc
        return False

    def _settle_queue_conflict(self, root: Path) -> bool:
        """Finish a merge that stopped on the queue file alone. False leaves it for merge --abort."""
        try:
            conflicted = self._git(root, "diff", "--name-only", "--diff-filter=U").split()
            if conflicted != [REQUESTS_FILE]:
                return False
            base, ours, theirs = (self._git(root, "show", f":{n}:{REQUESTS_FILE}") for n in (1, 2, 3))
        except GitError:
            return False
        text, problem = merge_queue(base, ours, theirs)
        if problem:
            return False
        target = root / REQUESTS_FILE
        if target.is_symlink() or target.resolve() != root / REQUESTS_FILE:
            return False
        temp = target.with_name(".requests.md.merge")
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, target)
        try:
            self._git(root, "add", "--", REQUESTS_FILE)
            self._git(root, "commit", "-q", "--no-edit")
        except GitError:
            return False
        return True
