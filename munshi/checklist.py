"""The numbered list of open things, and ticking them.

`open` shows to-dos (tasks, reminders, private items) and then notes
(captures), numbered in one run, and remembers the list. The evening
check-in shows the to-dos alone. `done 1 3`, `drop 4` and the other verbs
then act on the exact lines that were shown, so a number always means what
the founder saw. Code numbers, matches and ticks; no model is involved.
Notes joined the list 2026-11-22, so he can see and clear them on Signal.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from .dates import parse_due_field
from .guard import REQUESTS_FILE, TICKABLE, GuardError, WriteGuard, line_kind
from .skills.morning_brief import capture_text, reminder_text

MAX_SHOWN = 40
TODO_KINDS = ("task", "reminder", "private")
LIST_LIFETIME = timedelta(hours=24)  # numbers from an older list are not trusted
_DONE = re.compile(r"done\s*:?\s*((?:\d{1,2}[\s,]*(?:and\s+)?)+|all)", re.IGNORECASE)
_NUMBERS = re.compile(r"((?:\d{1,2}[\s,]*(?:and\s+)?)+)", re.IGNORECASE)
_ADDED = re.compile(r"- \[ \] (\d{4}-\d{2}-\d{2}) ")
_DUE = re.compile(r"\| due: (\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)\s*$")
_FULL_TEXT = re.compile(r"…?\s*\(full text: [^)]*\)\s*$")


def _queue_lines(brain: Path, kinds) -> list:
    """Open lines of the given kinds, outside code fences, oldest first."""
    try:
        text = (Path(brain) / REQUESTS_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    found, in_fence = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and line.startswith("- [ ] ") and line_kind(line) in kinds:
            found.append(line)
    return found


def todo_lines(brain: Path) -> list:
    """Open task, reminder and private lines, oldest first."""
    return _queue_lines(brain, TODO_KINDS)


def note_lines(brain: Path) -> list:
    """Open capture lines, newest first: the latest note is the one he remembers."""
    return list(reversed(_queue_lines(brain, ("capture",))))


def open_lines(brain: Path) -> list:
    """Everything the founder can act on from Signal: to-dos, then notes."""
    return todo_lines(brain) + note_lines(brain)


def _content_words(text: str) -> set:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _STOP and len(w) > 1}


_STOP = set(
    "a an the to of for and or in on at by me my i it is be remind reminder done did finished "
    "with about that this from please was were it's its so".split()
)


def match_words(brain: Path, lines: list, words: str) -> list:
    """The open lines a few words describe, best first. Empty when nothing fits well.

    For "done email the registrar": every line whose text holds most of the
    words sent. Only lines that tie for the best fit are returned, so the
    caller can ask when two fit equally.
    """
    wanted = _content_words(words)
    if not wanted:
        return []
    scored = []
    for line in lines:
        have = _content_words(describe(Path(brain), line, date.min))
        share = len(wanted & have) / len(wanted)
        if share >= 0.6:
            scored.append((share, line))
    if not scored:
        return []
    best = max(score for score, _ in scored)
    return [line for score, line in scored if score == best]


def describe(brain: Path, line: str, today: date) -> str:
    """One readable line for a queue line. A private item's text never leaves the Pi."""
    kind = line_kind(line)
    what = line.split(" | ")[2].strip()
    if kind == "task":
        text = _FULL_TEXT.sub("…", what) if "(full text:" in what else what
    elif kind == "reminder":
        text = reminder_text(capture_text(Path(brain), what))
    elif kind == "capture":
        text = capture_text(Path(brain), what)
    else:
        text = "A private item"
    extras = []
    due = _DUE.search(line)
    if due:
        day, at = parse_due_field(due.group(1))
        clock = f" {at:%H:%M}" if at else ""
        if day is not None:
            extras.append(
                f"due today{clock}" if day == today
                else f"overdue since {day:%-d %b}{clock}" if day < today
                else f"due {day:%-d %b}{clock}"
            )
    added = _ADDED.match(line)
    if added and date.fromisoformat(added.group(1)) == today:
        extras.append("new today")
    elif added and kind == "capture":
        extras.append(f"{date.fromisoformat(added.group(1)):%-d %b}")
    return text + (f" ({', '.join(extras)})" if extras else "")


def render(brain: Path, lines: list, today: date) -> str:
    """Numbered lines. When to-dos and notes are both shown, each gets a heading."""
    shown = lines[:MAX_SHOWN]
    todos = sum(1 for line in shown if line_kind(line) != "capture")
    headed = 0 < todos < len(shown)
    out = []
    for n, line in enumerate(shown, start=1):
        if headed and n == 1:
            out.append("To-dos")
        if headed and n == todos + 1:
            out += ["", f"Notes ({len(shown) - todos})"]
        out.append(f"{n}. {describe(brain, line, today)}")
    if len(lines) > MAX_SHOWN:
        out.append(f"…and {len(lines) - MAX_SHOWN} more. Clear some, then send open again.")
    return "\n".join(out)


def remember(state, lines: list, now: datetime) -> None:
    state.set(checklist=lines[:MAX_SHOWN], checklist_made=now.strftime("%Y-%m-%d %H:%M"))


def remembered(state, now: datetime) -> tuple:
    """(lines, problem): the last list shown, or why its numbers can't be used."""
    lines = state.get("checklist") or []
    if not lines:
        return [], "Send open first, so we agree on the numbers."
    try:
        made = datetime.strptime(state.get("checklist_made") or "", "%Y-%m-%d %H:%M")
    except ValueError:
        made = None
    if made is not None and now - made > LIST_LIFETIME:
        return [], f"That list is from {made:%-d %b}. Send open again, so we agree on the numbers."
    return lines, ""


def parse_numbers(text: str) -> list:
    """[3, 5] for "3 5" or "3, 5 and 7"; [] if the text is not just numbers."""
    match = _NUMBERS.fullmatch(text.strip().rstrip(".!"))
    return sorted({int(n) for n in re.findall(r"\d+", match.group(1))}) if match else []


def parse_done(text: str) -> Optional[object]:
    """[numbers] or 'all' for a message like 'done 1, 3 and 4'; None if it is not one."""
    match = _DONE.fullmatch(text.strip().rstrip(".!"))
    if not match:
        return None
    if match.group(1).lower() == "all":
        return "all"
    numbers = sorted({int(n) for n in re.findall(r"\d+", match.group(1))})
    return numbers or None


def mark_done(guard: WriteGuard, state, which, today: date, voice=None, now: datetime = None,
              outcome: str = "done") -> tuple:
    """Tick the chosen items of the remembered list. Returns (ticked texts, problems)."""
    remembered_lines, problem = remembered(state, now or datetime.combine(today, datetime.min.time()))
    if problem:
        return [], [problem]
    if which == "all":  # every to-do shown; notes are never cleared in bulk
        which = [n for n, line in enumerate(remembered_lines, start=1) if line_kind(line) != "capture"]
    numbers = which
    still_open = set(open_lines(guard.root()))
    done, problems = [], []
    for number in numbers:
        if not 1 <= number <= len(remembered_lines):
            problems.append(f"No {number} on the last list.")
            continue
        line = remembered_lines[number - 1]
        if line not in still_open:
            problems.append(voice.say("already_done", n=number) if voice else f"{number} was already done.")
            continue
        try:
            guard.tick_request(line, today, outcome)
        except GuardError as error:
            problems.append(f"{number} not ticked: {error}")
            continue
        done.append(describe(guard.root(), line, today))
    return done, problems
