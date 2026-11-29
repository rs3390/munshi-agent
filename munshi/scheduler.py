"""Runs each active skill when its schedule comes round.

Checked about once a minute. A run is recorded by the scheduled time it
answers, so a restart never repeats one. If the Pi was off or busy at that
time, the run happens late, but only within CATCH_UP of the scheduled time:
a 7:30 brief still arrives at 11:45, and is skipped at 12:15.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from .cron import Cron
from .skills import RUNNERS, load_skills, run_skill

log = logging.getLogger("munshi")

CATCH_UP = timedelta(hours=4, minutes=30)


def latest_due(cron: Cron, now: datetime):
    """The most recent scheduled minute within CATCH_UP of now, or None."""
    moment = now.replace(second=0, microsecond=0)
    for _ in range(int(CATCH_UP.total_seconds() // 60) + 1):
        if cron.matches(moment):
            return moment
        moment -= timedelta(minutes=1)
    return None


def tick(agent, now: datetime) -> list:
    """Run whatever is due. Returns the names of skills run."""
    ran = []
    runs = dict(agent.state.get("skill_runs", {}) or {})
    for skill in load_skills(agent.cfg.brain_path.expanduser()):
        if skill.status != "active" or skill.name not in RUNNERS:
            continue
        if skill.schedule.lower() in ("", "on request"):
            continue
        try:
            due = latest_due(Cron(skill.schedule), now)
        except ValueError as error:
            log.warning("skill %s: %s", skill.name, error)
            continue
        if due is None or runs.get(skill.name, "") >= due.isoformat():
            continue
        runs[skill.name] = due.isoformat()
        agent.state.set(skill_runs=runs)  # recorded first: a crash must not loop
        log.info("running skill %s (due %s)", skill.name, due.strftime("%H:%M"))
        run_skill(agent, skill.name, now)
        ran.append(skill.name)
    return ran
