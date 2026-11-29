"""Seeing and changing the queue from Signal. Added 2026-11-22.

The founder works his notes and to-dos from his phone:

  show 7              the full text of item 7 on the last list
  drop 7 9            clear them (ticked "dropped", never deleted)
  edit 7 <text>       new words for item 7
  remind 7 fri 5pm    give item 7 a day or a time; a note becomes a reminder
  done <words>        tick the one open item those words describe
  none                answer to the evening check-in: nothing finished
  done                tick the reminder that was just pinged

Nothing here rewrites a line or a file. A change is a replacement: a new
capture file and a new queue line are added, and the old line is ticked
"replaced by" the new one. The guard allows exactly that and no more.

A message that is only a day or a time, sent within FOLLOW_UP of a reminder,
moves that reminder ("due end of week" just after "remind me to ...").

Reminders with a time are pinged on Signal when the time comes (`ping_due`,
run by the schedule about twice a minute).
"""

from __future__ import annotations

import functools
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional

from . import actions, checklist, llm
from .dates import find_due, parse_due_field, say_due
from .guard import GuardError, line_kind

FOLLOW_UP = timedelta(minutes=10)      # a bare date this soon after a reminder moves it
CHECKIN_REPLY = timedelta(hours=4)     # "none" this soon after a list answers it
PING_LATE = timedelta(hours=12)        # a ping missed for longer is left to the brief
BARE_DONE = timedelta(hours=3)         # "done" this soon after a ping ticks it

@functools.lru_cache(maxsize=None)
def _none_pattern(name: str = ""):
    """"none", "nothing yet" and a sad face; the agent's configured name may follow."""
    extra = "|".join(["done", "yet", "today"] + ([re.escape(name.lower())] if name else []))
    return re.compile(
        r"(?:none|nothing|nada|nope|not yet|zero|0)(?:\s+(?:%s))*[\s!.,:;()\-/\\]*" % extra
        + r"|[:;]-?[/\\(|]+",
        re.IGNORECASE,
    )

# Words a bare day-or-time message may hold, beside the day or time itself.
_WHEN_WORDS = set(
    """due date make it change set to for actually no please instead on at by in the a an half of
    today tomorrow tmrw tmr tonight morning afternoon evening noon midday eod eow end next this
    day days week weeks wk wks hour hours hr hrs minute minutes min mins am pm after before
    monday tuesday wednesday thursday friday saturday sunday mon tue tues wed thu thur thurs fri sat sun
    jan january feb february mar march apr april may jun june jul july aug august sep sept september
    oct october nov november dec december""".split()
)
_WHEN_TOKEN = re.compile(r"\d{1,2}(?:[:.]\d{2})?(?:am|pm)?|\d{1,2}(?:st|nd|rd|th)|\d{4}-\d{2}-\d{2}")


def _now(agent) -> datetime:
    return agent.now()


def _reply(text: str, label: str) -> llm.Reply:
    return llm.Reply(text=text, label=label)


def _brain(agent) -> Path:
    return agent.guard.root()


def capture_body(brain: Path, pointer: str) -> str:
    """The whole text of a capture, without its frontmatter."""
    if not pointer.startswith("inbox/captures/") or ".." in pointer:
        return pointer
    try:
        raw = (Path(brain) / pointer).read_text(encoding="utf-8")
    except OSError:
        return "(capture file not found)"
    return re.sub(r"\A---\n.*?\n---\n", "", raw, flags=re.DOTALL).strip()


def _what(line: str) -> str:
    return line.split(" | ")[2].strip()


def _due_of(line: str) -> tuple:
    return parse_due_field(line.rsplit("| due: ", 1)[-1])


def _full_text(brain: Path, line: str) -> str:
    """What the item says, in full. A task's text is in its line."""
    what = _what(line)
    if line_kind(line) == "task":
        full = re.search(r"\(full text: (inbox/captures/[^)]*)\)\s*$", what)
        return capture_body(brain, full.group(1)) if full else what
    return capture_body(brain, what)


# --- picking an item by number ----------------------------------------------------


def _pick(agent, number: int) -> tuple:
    """(line, problem) for a number on the last list shown."""
    lines, problem = checklist.remembered(agent.state, _now(agent))
    if problem:
        return None, problem
    if not 1 <= number <= len(lines):
        return None, f"No {number} on the last list."
    line = lines[number - 1]
    if line not in set(checklist.open_lines(_brain(agent))):
        return None, agent.voice.say("already_done", n=number)
    return line, ""


def _swap_remembered(agent, old: str, new: str) -> None:
    """Keep the number pointing at the item after it was replaced."""
    lines = agent.state.get("checklist") or []
    if old in lines:
        lines[lines.index(old)] = new
        agent.state.set(checklist=lines)


# --- the replacement every change is made of --------------------------------------


def supersede(agent, line: str, *, text: Optional[str] = None, kind: Optional[str] = None,
              due: Optional[date] = None, at: Optional[time] = None, keep_due: bool = True) -> str:
    """Add the new version of a line, then tick the old one "replaced by" it. Returns the new line.

    The new line is added before the old one is ticked: if the tick fails,
    the founder sees the item twice, never not at all.
    """
    now = _now(agent)
    brain = _brain(agent)
    old_kind = line_kind(line)
    new_kind = kind or old_kind
    new_text = text if text is not None else _full_text(brain, line)
    if keep_due and due is None:
        due, at = _due_of(line)
    if old_kind == "task" and new_kind == "task":
        new_line = actions.queue_task(agent.guard, new_text, now, due=due)
        pointer = f"task added {now:%Y-%m-%d %H:%M}"
    else:
        replaces = _what(line) if old_kind != "task" else f"task: {_what(line)}"
        pointer, new_line = actions.save_capture_line(
            agent.guard, new_text, now, kind=new_kind, due=due, at=at, replaces=replaces
        )
    agent.guard.tick_request(line, now.date(), "replaced", pointer)
    _swap_remembered(agent, line, new_line)
    if new_kind == "reminder":
        agent.state.set(last_reminder={"line": new_line, "at": now.strftime("%Y-%m-%d %H:%M")})
    return new_line


def _writes_allowed(agent, label: str) -> Optional[llm.Reply]:
    if agent.state.paused:
        return _reply(agent.voice.say("paused"), label)
    return None


# --- the verbs --------------------------------------------------------------------


def show(agent, number: int) -> llm.Reply:
    line, problem = _pick(agent, number)
    if problem:
        return _reply(problem, "show")
    brain = _brain(agent)
    kind = line_kind(line)
    day, at = _due_of(line)
    added = line[6:16]
    head = f"{number}. {kind}, added {date.fromisoformat(added):%-d %b}" + (f", due {say_due(day, at)}" if day else "")
    return _reply(f"{head}\n\n{_full_text(brain, line)}", "show")


def drop(agent, numbers: list) -> llm.Reply:
    blocked = _writes_allowed(agent, "drop")
    if blocked:
        return blocked
    if not numbers:
        return _reply("Drop which? Send drop and the numbers, like drop 4 7.", "drop")
    try:
        dropped, problems = checklist.mark_done(
            agent.guard, agent.state, numbers, _now(agent).date(), agent.voice, now=_now(agent), outcome="dropped"
        )
    except GuardError as exc:
        return _reply(f"Nothing dropped. {exc}", "error")
    parts = []
    if dropped:
        synced = agent._sync_queue(f"{agent.cfg.name}: dropped {len(dropped)} the founder named")
        parts.append(agent.voice.say("dropped_head") + "\n" + "\n".join(f"- {t}" for t in dropped) + synced)
    parts += problems
    parts.append(f"{actions.pending_count(agent.guard)} waiting.")
    return _reply("\n".join(parts), "drop")


def edit(agent, number: int, text: str) -> llm.Reply:
    blocked = _writes_allowed(agent, "edit")
    if blocked:
        return blocked
    if not text.strip():
        return _reply(f"Edit {number} to what? Send edit {number} and the new words.", "edit")
    line, problem = _pick(agent, number)
    if problem:
        return _reply(problem, "edit")
    day, at = find_due(text, _now(agent)) if line_kind(line) in ("reminder", "private") else (None, None)
    try:
        new_line = supersede(agent, line, text=text.strip(), due=day, at=at, keep_due=day is None)
    except GuardError as exc:
        return _reply(f"Not changed. {exc}", "error")
    synced = agent._sync_queue(f"{agent.cfg.name}: replaced 1 the founder edited")
    shown = checklist.describe(_brain(agent), new_line, _now(agent).date())
    return _reply(f"{agent.voice.say('changed', n=number)} {shown}{synced}", "edit")


def reschedule(agent, number: int, when: str) -> llm.Reply:
    """remind 7 fri 5pm: give an item a day or time. A note or a task becomes a reminder."""
    blocked = _writes_allowed(agent, "remind")
    if blocked:
        return blocked
    day, at = find_due(when, _now(agent))
    if day is None:
        return _reply(f"I couldn't read a day or time in \"{when}\". Try remind {number} fri, or remind {number} 5pm.", "remind")
    line, problem = _pick(agent, number)
    if problem:
        return _reply(problem, "remind")
    kind = "private" if line_kind(line) == "private" else "reminder"
    try:
        supersede(agent, line, kind=kind, due=day, at=at, keep_due=False)
    except GuardError as exc:
        return _reply(f"Not changed. {exc}", "error")
    synced = agent._sync_queue(f"{agent.cfg.name}: replaced 1 the founder rescheduled")
    return _reply(agent.voice.say("reminder_dated", date=say_due(day, at)) + synced, "remind")


def done_by_words(agent, words: str) -> Optional[llm.Reply]:
    """done email the registrar: tick the one open item those words describe.

    None when nothing open fits: then the message is sorted like any other,
    so "done with the case, it was great" is still a note.
    """
    brain = _brain(agent)
    found = checklist.match_words(brain, checklist.open_lines(brain), words)
    if not found:
        return None
    blocked = _writes_allowed(agent, "done")
    if blocked:
        return blocked
    if len(found) > 1:
        checklist.remember(agent.state, found, _now(agent))
        listing = checklist.render(brain, found, _now(agent).date())
        return _reply(f"Which one?\n{listing}\n\nSend done and the number.", "done")
    line = found[0]
    try:
        agent.guard.tick_request(line, _now(agent).date())
    except GuardError as exc:
        return _reply(f"Nothing ticked. {exc}", "error")
    synced = agent._sync_queue(f"{agent.cfg.name}: ticked 1 the founder marked done")
    shown = checklist.describe(brain, line, _now(agent).date())
    return _reply(f"{agent.voice.say('ticked_head')}\n- {shown}{synced}\n{actions.pending_count(agent.guard)} waiting.", "done")


def done_last_ping(agent) -> Optional[llm.Reply]:
    """A bare "done" soon after a ping ticks the reminder pinged. None if there was no recent ping."""
    last = agent.state.get("last_ping") or {}
    try:
        at = datetime.strptime(last.get("at", ""), "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    if _now(agent) - at > BARE_DONE:
        return None
    line = last.get("line", "")
    brain = _brain(agent)
    if line not in set(checklist.open_lines(brain)):
        return _reply("That one is already done.", "done")
    blocked = _writes_allowed(agent, "done")
    if blocked:
        return blocked
    try:
        agent.guard.tick_request(line, _now(agent).date())
    except GuardError as exc:
        return _reply(f"Nothing ticked. {exc}", "error")
    synced = agent._sync_queue(f"{agent.cfg.name}: ticked 1 the founder marked done")
    shown = checklist.describe(brain, line, _now(agent).date())
    return _reply(f"{agent.voice.say('ticked_head')}\n- {shown}{synced}", "done")


def is_none(text: str, name: str = "") -> bool:
    return bool(_none_pattern(name.lower()).fullmatch(text.strip()))


def answer_none(agent) -> Optional[llm.Reply]:
    """"none" soon after a list: nothing finished, nothing filed. None if no list was recent."""
    try:
        made = datetime.strptime(agent.state.get("checklist_made") or "", "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    if _now(agent) - made > CHECKIN_REPLY:
        return None
    return _reply(agent.voice.say("none_done"), "done")


def is_bare_when(text: str, now: datetime) -> bool:
    """True for "due end of week", "fri 5pm", "make it tomorrow": a day or time and nothing else."""
    if find_due(text, now) == (None, None):
        return False
    tokens = re.findall(r"[a-z0-9:.\-]+", text.lower().replace("'", ""))
    return bool(tokens) and len(tokens) <= 8 and all(
        t.strip(".") in _WHEN_WORDS or _WHEN_TOKEN.fullmatch(t.strip(".")) for t in tokens
    )


def follow_up(agent, text: str) -> Optional[llm.Reply]:
    """A bare day or time just after a reminder moves that reminder. None when it doesn't apply."""
    last = agent.state.get("last_reminder") or {}
    try:
        at = datetime.strptime(last.get("at", ""), "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    now = _now(agent)
    if now - at > FOLLOW_UP or not is_bare_when(text, now):
        return None
    line = last.get("line", "")
    if line not in set(checklist.open_lines(_brain(agent))):
        return None
    blocked = _writes_allowed(agent, "reminder")
    if blocked:
        return blocked
    day, clock = find_due(text, now)
    try:
        supersede(agent, line, due=day, at=clock, keep_due=False)
    except GuardError as exc:
        return _reply(f"Not changed. {exc}", "error")
    synced = agent._sync_queue(f"{agent.cfg.name}: replaced 1 the founder rescheduled")
    what = checklist.describe(_brain(agent), line, date.max).split(" (")[0]
    return _reply(f"{agent.voice.say('moved')} {what}, {say_due(day, clock)}.{synced}", "reminder")


# --- pings --------------------------------------------------------------------------


def ping_due(agent, now: datetime) -> list:
    """Put a Signal message in the outbox for each timed reminder whose time has come.

    Each line is pinged once (remembered in state). A ping more than
    PING_LATE late is skipped: the morning brief lists it as overdue.
    Returns the lines pinged.
    """
    brain = agent.cfg.brain_path.expanduser()
    pinged = list(agent.state.get("pinged") or [])
    sent = []
    for line in checklist.todo_lines(brain):
        day, at = _due_of(line)
        if day is None or at is None or line in pinged:
            continue
        due = datetime.combine(day, at)
        if due > now:
            continue
        pinged.append(line)
        if now - due > PING_LATE:
            continue
        text = checklist.describe(brain, line, date.max).split(" (")[0]
        late = f" (was due {at:%H:%M})" if now - due > timedelta(minutes=15) else ""
        message = f"{agent.voice.say('ping_head', time=f'{at:%H:%M}')} {text}{late}\n\n{agent.voice.say('ping_tail')}"
        agent.outbox.put("reminder", message, now)
        agent.state.set(last_ping={"line": line, "at": now.strftime("%Y-%m-%d %H:%M")})
        sent.append(line)
    agent.state.set(pinged=pinged[-200:])
    return sent
