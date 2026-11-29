"""Scheduled and on-request jobs.

Each skill's spec is agent/skills/<name>/SKILL.md in the brain; its `status`
and `schedule` there decide whether and when it runs, so a skill is switched
on by a merge. Its logic is code here: code gathers and counts, the model at
most writes a line. Results go to the outbox, never into the brain.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..outbox import Outbox
from . import evening_checkin, morning_brief

log = logging.getLogger("munshi")

RUNNERS = {"morning-brief": morning_brief.run, "evening-checkin": evening_checkin.run}
SKILLS_DIR = "agent/skills"

_FRONTMATTER = re.compile(r"\A---[ \t]*\n(.*?)\n---", re.DOTALL)


@dataclass
class Skill:
    name: str
    schedule: str
    status: str


def load_skills(brain: Path) -> list:
    """Skills whose SKILL.md parses. A broken one is skipped and logged."""
    found = []
    for spec in sorted((Path(brain) / SKILLS_DIR).glob("*/SKILL.md")):
        match = _FRONTMATTER.match(spec.read_text(encoding="utf-8"))
        if not match:
            log.warning("skill %s has no frontmatter; skipped", spec.parent.name)
            continue
        fields = {}
        for line in match.group(1).splitlines():
            key, sep, value = line.partition(":")
            if sep:
                fields[key.strip().lower()] = value.strip().strip("'\"")
        found.append(
            Skill(
                name=fields.get("name") or spec.parent.name,
                schedule=fields.get("schedule", "on request"),
                status=fields.get("status", "draft").lower(),
            )
        )
    return found


def run_skill(agent, name: str, now: datetime) -> str:
    """Run one skill and put its result in the outbox. A failure is reported there too."""
    runner = RUNNERS.get(name)
    if runner is None:
        raise KeyError(f"no code for a skill named {name!r}")
    try:
        text = runner(agent, now)
    except Exception as error:  # a broken skill must not stop the service
        log.exception("skill %s failed", name)
        text = f"{name} failed at {now:%H:%M}: {error}"
    Outbox(agent.cfg.state_dir / "outbox").put(name, text, now)
    return text
