"""What the agent does with a sorted message. Every write goes through the guard."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import Optional

from .dates import due_field
from .guard import REQUESTS_FILE, GuardError, WriteGuard

DESCRIPTION_CHARS = 160


def _stamp(now: datetime) -> str:
    return now.strftime("%Y-%m-%d %H:%M")


def _due(due: Optional[date], at: Optional[time] = None) -> str:
    return due_field(due, at)


def _one_line(text: str) -> str:
    """Make free text safe to sit in one queue line."""
    flat = re.sub(r"\s+", " ", text).strip().replace("|", "/")
    return flat


def save_capture(
    guard: WriteGuard, text: str, now: datetime, *, kind: str = "capture", due: Optional[date] = None,
    at: Optional[time] = None, replaces: str = "",
) -> str:
    """Store the text on the Pi and add a pointer line. Returns the capture's path."""
    return save_capture_line(guard, text, now, kind=kind, due=due, at=at, replaces=replaces)[0]


def save_capture_line(
    guard: WriteGuard, text: str, now: datetime, *, kind: str = "capture", due: Optional[date] = None,
    at: Optional[time] = None, replaces: str = "",
) -> tuple:
    """As save_capture, returning (path, the queue line added).

    `replaces` names what an edit on Signal supersedes, so a session filing
    the new note knows the old one is not a second note.
    """
    body = (
        "---\n"
        f"captured: {_stamp(now)}\n"
        f"kind: {kind}\n"
        f"due: {_due(due, at)}\n"
        + (f"replaces: {_one_line(replaces)}\n" if replaces else "")
        + "status: unfiled\n"
        "---\n\n"
        f"{text.strip()}\n"
    )
    base = now.strftime("%Y-%m-%d-%H%M")
    path = None
    for attempt in range(1, 200):
        name = f"{base}.md" if attempt == 1 else f"{base}-{attempt}.md"
        try:
            path = guard.create_capture(name, body)
            break
        except GuardError as exc:
            if "already exists" not in str(exc):
                raise
    if path is None:
        raise GuardError("too many captures in the same minute")
    line = f"- [ ] {_stamp(now)} | {kind} | {path} | due: {_due(due, at)}"
    guard.append_request(line)
    return path, line


def queue_task(guard: WriteGuard, text: str, now: datetime, *, due: Optional[date] = None) -> str:
    """Add a task line and return it. Long or multi-line requests keep their full text on the Pi."""
    flat = _one_line(text)
    if len(flat) <= DESCRIPTION_CHARS and "\n" not in text.strip():
        description = flat
    else:
        base = now.strftime("%Y-%m-%d-%H%M")
        body = f"---\ncaptured: {_stamp(now)}\nkind: task\ndue: {_due(due)}\nstatus: unfiled\n---\n\n{text.strip()}\n"
        path = None
        for attempt in range(1, 200):
            name = f"{base}.md" if attempt == 1 else f"{base}-{attempt}.md"
            try:
                path = guard.create_capture(name, body)
                break
            except GuardError as exc:
                if "already exists" not in str(exc):
                    raise
        if path is None:
            raise GuardError("too many captures in the same minute")
        description = f"{flat[:100].rstrip()}… (full text: {path})"
    line = f"- [ ] {_stamp(now)} | task | {description} | due: {_due(due)}"
    guard.append_request(line)
    return line


def pending_count(guard: WriteGuard) -> int:
    try:
        text = (guard.root() / REQUESTS_FILE).read_text(encoding="utf-8")
    except (OSError, GuardError):
        return 0
    in_fence = False
    count = 0
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and line.startswith("- [ ] "):
            count += 1
    return count
