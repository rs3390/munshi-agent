"""The morning brief: reminders due, the validation milestone, the open queue,
and news from the feeds in agent/skills/morning-brief/feeds.md.

Code builds every line. The model writes one opening line from the brain's
part of the brief, never the news; if it fails, the brief goes without.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from .. import llm, news, poetry
from ..prompt import OPENER_REQUEST, PERSONA_INTRO, persona_card

REQUESTS_FILE = "agent/requests.md"
CONTEXT_FILE = "startup/context.md"

_LINE = re.compile(
    r"- \[ \] (\d{4}-\d{2}-\d{2}) \d{2}:\d{2} \| (\w+) \| (.+?) \| due: (\d{4}-\d{2}-\d{2}|-)(?: \d{2}:\d{2})?\s*$"
)
_DEADLINE = re.compile(r"[Bb]y the end of ([A-Z][a-z]+) (\d{4})")
_MONTHS = {name: number for number, name in enumerate(calendar.month_name) if name}


@dataclass
class Item:
    added: date
    kind: str
    description: str
    due: Optional[date]


def open_items(brain: Path) -> list:
    """Unticked queue lines, outside code fences, oldest first."""
    try:
        text = (brain / REQUESTS_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    items, in_fence = [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        match = None if in_fence else _LINE.match(line)
        if match:
            added, kind, description, due = match.groups()
            items.append(
                Item(date.fromisoformat(added), kind, description.strip(),
                     None if due == "-" else date.fromisoformat(due))
            )
    return sorted(items, key=lambda item: item.added)


def capture_text(brain: Path, pointer: str) -> str:
    """The first line of a capture's text, read from the Pi's inbox."""
    if not pointer.startswith("inbox/captures/") or ".." in pointer:
        return pointer
    try:
        raw = (brain / pointer).read_text(encoding="utf-8")
    except OSError:
        return "(capture file not found)"
    body = re.sub(r"\A---\n.*?\n---\n", "", raw, flags=re.DOTALL).strip()
    first = body.splitlines()[0] if body else ""
    return first if len(first) <= 120 else first[:117].rstrip() + "…"


_REMIND = re.compile(r"^(?:remind(?:er)?:?\s+(?:me\s+)?(?:to\s+|about\s+|that\s+)?)", re.IGNORECASE)


# "at 5pm to", "in 2 hours to", "tomorrow at 9 to": a time said before the thing to do.
_LEAD_WHEN = re.compile(
    r"^(?:(?:today|tomorrow|tonight|this (?:morning|afternoon|evening))\s+)?"
    r"(?:(?:at|by)\s+\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?|in\s+(?:\d{1,2}|an?|half an?)\s+(?:hours?|hrs?|minutes?|mins?))"
    r"\s+(?:to\s+|about\s+)?",
    re.IGNORECASE,
)


def reminder_text(text: str) -> str:
    """The thing to do, without the "remind me to" or the time it was sent with."""
    stripped = _LEAD_WHEN.sub("", _REMIND.sub("", text).strip()).strip()
    return stripped[:1].upper() + stripped[1:] if stripped else text


def milestone(brain: Path, today: date) -> Optional[str]:
    """The first validation milestone in startup/context.md, with days left."""
    try:
        text = (brain / CONTEXT_FILE).read_text(encoding="utf-8")
    except OSError:
        return None
    section = re.search(r"^## Next validation milestones\s*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if not section:
        return None
    first = re.search(r"^\s*1\.\s+(.+)$", section.group(1), re.MULTILINE)
    if not first:
        return None
    line = first.group(1).replace("**", "").strip()
    deadline = _DEADLINE.search(line)
    if not deadline or deadline.group(1) not in _MONTHS:
        return line
    year, month = int(deadline.group(2)), _MONTHS[deadline.group(1)]
    end = date(year, month, calendar.monthrange(year, month)[1])
    left = (end - today).days
    goal = re.sub(r"^[Bb]y the end of [A-Z][a-z]+ \d{4}:\s*", "", line).rstrip(".")
    if left < 0:
        return f"{goal}: deadline passed {end:%-d %b}."
    return f"{goal} by {end:%-d %b}: {left} day{'s' if left != 1 else ''} left."


def _age(added: date, today: date) -> str:
    days = (today - added).days
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"


def build(brain: Path, today: date) -> str:
    """Every line of the brief that code writes."""
    items = open_items(brain)
    lines = []

    due = [i for i in items if i.kind == "reminder" and i.due and i.due <= today]
    if due:
        lines.append("Reminders")
        for item in due:
            when = "due today" if item.due == today else f"overdue since {item.due:%-d %b}"
            lines.append(f"- {reminder_text(capture_text(brain, item.description))} ({when})")
        lines.append("")

    goal = milestone(brain, today)
    if goal:
        lines += ["Milestone", f"- {goal}", ""]

    lines.append("Queue")
    if items:
        oldest = items[0]
        if oldest.kind in ("task", "skill"):
            what = oldest.description
        elif oldest.kind == "private":
            what = "a private note"  # its text stays on the Pi, out of messages
        else:
            what = f'{oldest.kind} "{capture_text(brain, oldest.description)}"' 
        lines.append(f"- {len(items)} waiting. Oldest: {what}, added {_age(oldest.added, today)}.")
    else:
        lines.append("- Empty.")
    return "\n".join(lines).strip()


def opener(agent, body: str) -> str:
    """One line from the model, built only from the brief. Empty if it fails."""
    try:
        reply = agent.chat(
            agent.cfg.host,
            agent.cfg.default_model,
            [
                {"role": "system", "content": agent.system()},
                {"role": "user", "content": OPENER_REQUEST.format(brief=body, persona=_persona(agent))},
            ],
            options={"num_ctx": agent.cfg.num_ctx, "temperature": 0.3, "num_predict": 40},
            keep_alive=agent.cfg.keep_alive,
            timeout=agent.cfg.timeout_seconds,
        )
    except llm.ModelError:
        return ""
    line = " ".join(reply.text.split()).strip('"')
    return line if len(line) <= 200 else line[:197].rstrip() + "…"


def _persona(agent) -> str:
    if agent.voice.plain:
        return ""
    card = persona_card(agent.cfg.brain_path.expanduser())
    return PERSONA_INTRO + card if card else ""


def todays_sher(agent, now: datetime) -> str:
    """One couplet for the brief, quoted exactly. Empty unless brief_couplet is on, or with no diwan."""
    if not agent.cfg.brief_couplet:
        return ""
    sher = poetry.pick(poetry.load(agent.cfg.poetry_file), agent.state, now.date())
    return sher.text() if sher else ""


def run(agent, now: datetime, fetcher=news.fetch) -> str:
    body = build(agent.cfg.brain_path.expanduser(), now.date())
    first = opener(agent, body)  # before the news: feed text never reaches the model
    try:
        headlines = news.section(agent, now, fetcher)
    except Exception as error:  # news is extra; the brief goes out regardless
        news.log.warning("news failed: %s", error)
        headlines = ""
    head = agent.voice.say("brief_head", date=f"{now:%a %-d %b}")
    nudge = agent.voice.say("overdue_nudge") if "(overdue since" in body else ""
    sher = todays_sher(agent, now)
    return "\n\n".join(part for part in (head, first, nudge, body, headlines, sher) if part)
