"""How the agent says the things code says.

Every fixed line the agent sends is in PLAIN below, in English. A persona can
say them differently. With `voice = persona` in config.ini (or MUNSHI_VOICE=persona)
the agent reads agent/VOICE.md in the brain: one `## <key>` heading for each kind
of message, one `- ` bullet for each way of saying it. Keys are those of PLAIN.
Code picks a variant at random, never the same one twice running.

A line is used only if the {placeholders} in it are exactly those of its plain
twin, so that a persona can change the words and never the facts. Anything
else falls back to the plain line, with a warning in the log: a missing file, an
unknown key, a key with no lines, a line with other placeholders.

Any value of the voice setting but `persona` is read as `plain`, which the evals
use so that scores do not depend on wording.
"""

from __future__ import annotations

import logging
import os
import random
import re
import string
from pathlib import Path

log = logging.getLogger("munshi")

PLAIN = {
    "captured": "Captured.",
    "reminder_dated": "Reminder saved for {date}.",
    "reminder_undated": "Reminder saved, with no date.",
    "private": "Saved privately. The text stays on the Pi.",
    "queued": "Queued for a session.",
    "refused": "I can't do that. It is outside what I'm allowed to change.",
    "not_found": "Not in the brain.",
    "paused": "Paused, so nothing was saved. Send resume to continue.",
    "stop": "Paused. I'll still answer lookups. Send resume to continue.",
    "resume": "Resumed.",
    "menu_head": "Here is what I can do.",
    "menu_tail": "Anything else, I sort myself.",
    "open_tail": "Send done 1 3, drop 4, show 5, edit 5 <words>, or remind 6 fri 5pm.",
    "nothing_open": "Nothing open.",
    "ticked_head": "Ticked:",
    "already_done": "{n} was already done.",
    "evening_head": "Evening check. {count} open{new}.",
    "evening_ask": "Which did you finish? Reply done and the numbers, like done 1 3.",
    "evening_nothing": "Evening check: nothing open. A clear day.",
    "overdue_nudge": "",
    "brief_head": "Morning brief, {date}",
    "unreachable": "{agent} isn't answering right now. Try again in a minute.",
    "text_only": "I can only read text for now.",
    "no_diwan": "No poetry on this Pi yet. Run deploy/fetch-poetry.sh.",
    "no_sher": "No couplet on that.",
    "offer_head": "From your note:",
    "offer_tail": "Reply yes to set {them}{pick}, or no.",
    "offer_set": "Reminders set:",
    "offer_dropped": "Dropped. Nothing set.",
    "no_offers": "Nothing waiting for a yes.",
    "no_wiki_hit": "Nothing on that in Wikipedia.",
    "none_done": "Nothing ticked. They stay open.",
    "dropped_head": "Dropped:",
    "changed": "Changed {n}:",
    "moved": "Moved:",
    "ping_head": "Reminder, {time}:",
    "ping_tail": "Reply done when it's done.",
    "notes_waiting": "And {count} {notes}. Send open to see them.",
    "undated_hint": "Send a day or a time now and I'll set it.",
    "not_in_diwan": "{poet} isn't in my diwan. It holds {poets}: poets who died before 1925, whose verse is free to quote.",
    "no_sher_by": "No couplet of {poet}'s on that in my diwan.",
}

VOICES = ("plain", "persona")
VOICE_FILE = "agent/VOICE.md"
MAX_VOICE_BYTES = 200_000

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def placeholders(text: str):
    """The names in a format string's {placeholders}, or None if it holds something the agent will not fill.

    Only plain names count: no {0}, no {name.attribute}, no conversion or format spec."""
    names = set()
    try:
        for _literal, field, spec, conversion in string.Formatter().parse(text):
            if field is None:
                continue
            if spec or conversion or not field.isidentifier():
                return None
            names.add(field)
    except ValueError:
        return None
    return frozenset(names)


def parse_voice_file(text: str) -> tuple:
    """(lines, problems) from the text of agent/VOICE.md.

    lines maps a key to its usable variants. problems says, one sentence each, what was dropped.
    Comments (<!-- -->), headings of other levels and any prose are ignored."""
    lines: dict = {}
    problems: list = []
    current = None
    for raw in _COMMENT.sub("", text).splitlines():
        line = raw.strip()
        if line.startswith("## "):
            key = line[3:].strip()
            if key in PLAIN:
                current = key
            else:
                current = None
                problems.append(f"unknown key '{key}' dropped")
            continue
        if not line.startswith("- ") or current is None:
            continue
        variant = line[2:].strip()
        if not variant:
            continue
        wanted = placeholders(PLAIN[current])
        found = placeholders(variant)
        if found is None:
            problems.append(f"{current}: dropped a line with a placeholder the agent cannot fill: {variant[:50]}")
        elif found != wanted and found != wanted - {"agent"}:
            # A persona speaks as itself, so it may leave out its own name. Facts it may not.
            problems.append(
                f"{current}: dropped a line whose placeholders {sorted(found)} differ from the plain line's "
                f"{sorted(wanted)}: {variant[:50]}"
            )
        else:
            lines.setdefault(current, []).append(variant)
    return lines, problems


class Voice:
    def __init__(
        self,
        name: str = "plain",
        rng: random.Random | None = None,
        agent_name: str = "the agent",
        voice_file: Path | None = None,
    ):
        self.name = name if name in VOICES else "plain"  # an unknown name must not switch a persona on
        self.agent_name = agent_name
        self.rng = rng or random.Random()
        self.voice_file = Path(voice_file) if voice_file else None
        self._last: dict = {}
        self._lines: dict = {}
        self._stamp = "unread"
        self._refresh()

    @property
    def plain(self) -> bool:
        return self.name == "plain"

    def _refresh(self) -> None:
        """Read agent/VOICE.md again when it has changed, so a persona synced in needs no restart."""
        if self.plain or self.voice_file is None:
            return
        try:
            info = self.voice_file.stat()
            stamp = (info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        if stamp == self._stamp:
            return
        self._stamp = stamp
        self._lines = {}
        if stamp is None:
            log.warning("%s is missing; every line is plain", VOICE_FILE)
            return
        if stamp[1] > MAX_VOICE_BYTES:
            log.warning("%s is over %d bytes; ignored, every line is plain", VOICE_FILE, MAX_VOICE_BYTES)
            return
        try:
            text = self.voice_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("%s cannot be read (%s); every line is plain", VOICE_FILE, exc)
            return
        self._lines, problems = parse_voice_file(text)
        for problem in problems:
            log.warning("%s: %s", VOICE_FILE, problem)

    def say(self, key: str, **values) -> str:
        values.setdefault("agent", self.agent_name)
        self._refresh()
        options = self._lines.get(key)
        if self.plain or not options:
            return PLAIN[key].format(**values)
        if len(options) > 1:
            options = [o for o in options if o != self._last.get(key)] or options
        choice = self.rng.choice(options)
        self._last[key] = choice
        return choice.format(**values)


def voice_name(raw) -> str:
    """plain or persona. Anything else is plain, with a warning."""
    name = str(raw or "plain").strip().lower()
    if name in VOICES:
        return name
    log.warning("voice %r is not 'plain' or 'persona'; using plain", raw)
    return "plain"


def for_config(cfg) -> Voice:
    name = voice_name(os.environ.get("MUNSHI_VOICE") or getattr(cfg, "voice", "plain"))
    brain = getattr(cfg, "brain_path", None)
    return Voice(
        name,
        agent_name=getattr(cfg, "name", "the agent"),
        voice_file=Path(brain).expanduser() / VOICE_FILE if brain else None,
    )
