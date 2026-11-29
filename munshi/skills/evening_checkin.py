"""The evening check-in: the open tasks, reminders and private items, numbered,
so the founder can reply `done 1 3` and have them ticked. Notes are not
listed, only counted: `open` shows them (2026-11-22).

Code builds every line and remembers the list it sent, so the numbers in a
reply mean what he saw. No model runs. Nothing is written to the brain here;
ticking happens only when he answers.
"""

from __future__ import annotations

from datetime import datetime

def run(agent, now: datetime) -> str:
    from .. import checklist  # here, not at the top: checklist imports the skills package

    brain = agent.cfg.brain_path.expanduser()
    lines = checklist.todo_lines(brain)
    notes = len(checklist.note_lines(brain))
    waiting = agent.voice.say("notes_waiting", count=notes, notes="note" if notes == 1 else "notes") if notes else ""
    if not lines:
        return agent.voice.say("evening_nothing") + (f"\n\n{waiting}" if waiting else "")
    checklist.remember(agent.state, lines, now)
    new_today = sum(1 for line in lines if line.startswith(f"- [ ] {now:%Y-%m-%d} "))
    head = agent.voice.say("evening_head", count=len(lines), new=f", {new_today} new today" if new_today else "")
    listing = checklist.render(brain, lines, now.date())
    parts = [head, "", listing, "", agent.voice.say("evening_ask")]
    if waiting:
        parts += ["", waiting]
    nudge = agent.voice.say("overdue_nudge") if "overdue since" in listing else ""
    if nudge:
        parts[2:2] = [nudge, ""]
    return "\n".join(parts)
