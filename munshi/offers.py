"""Offers from promises spotted in notes. The model reads; code dates, offers and sets.

A saved note is queued here and read later, by the scheduler, so the note's
own reply stays instant. Any promise found comes back as an outbox message:

    From your note:
    1. Remind you on Fri 27 Nov: send the deck?
    2. Check with you on Sat 28 Nov whether Lauren came through?
    Reply yes to set them, yes 1 to pick, or no.

Nothing is set until the founder replies yes. A yes saves a reminder through
the guard, the same as `remind`. Offers without a date ask when; they cannot
be set with yes. Only the latest batch of offers is kept.

The setup (A, B3 or D) is the one scored in the brain's agent/evals/commitments.md.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from . import actions, llm
from .promises import Promise, offer, read_note, schema_for

log = logging.getLogger("munshi")

QUEUE_KEY = "promise_queue"
OFFERS_KEY = "promise_offers"
MAX_QUEUED = 20
SETTABLE = ("mine", "owed")

_YES = re.compile(r"(?:yes|haan|han|ha)((?:[\s,]+\d+)*)[\s!.]*", re.IGNORECASE)
_NO = re.compile(r"(?:no|nahin|nahi)[\s!.]*", re.IGNORECASE)


def parse_answer(text: str) -> Optional[tuple]:
    """("yes", [numbers]) or ("no", []) for a bare answer, else None."""
    stripped = text.strip()
    match = _YES.fullmatch(stripped)
    if match:
        return "yes", [int(n) for n in re.findall(r"\d+", match.group(1))]
    if _NO.fullmatch(stripped):
        return "no", []
    return None


# --- queue -------------------------------------------------------------------


def enqueue(state, text: str, now: datetime) -> None:
    """Remember a saved note to read for promises. Kept in the Pi's state only."""
    queued = list(state.get(QUEUE_KEY, []) or [])
    queued.append({"text": text, "sent": now.date().isoformat()})
    state.set(**{QUEUE_KEY: queued[-MAX_QUEUED:]})


def _setup(cfg):
    """(rules, examples, schema, model, temperature, longest, readings) for the configured setup."""
    from . import eval_commitments as ev  # the setups live with the eval that scores them

    name = cfg.promise_setup.strip().upper()
    readings = 3 if name == "D" else 1
    base = "B3" if name == "D" else name
    if base not in ev.SETUPS:
        raise ValueError(f"unknown promise setup {cfg.promise_setup!r}")
    role, use_examples, think, temperature, longest, rules = ev.SETUPS[base]
    field = ev.PERSON_FIELD.get(base, "who")
    examples = None
    if use_examples:
        path = cfg.brain_path.expanduser() / cfg.promise_eval
        examples, problems = ev.worked_examples(path, field)
        for rid, why in problems.items():  # a bad pair teaches the model wrong; drop it, keep the rest
            log.warning("promise example %s dropped: %s", rid, why)
        if not examples:
            log.warning("no usable worked examples in %s; reading notes without them", cfg.promise_eval)
            examples = None
    if readings > 1:
        temperature = 0.7  # three readings must be free to differ
    model = cfg.default_model if role == "default" else cfg.reasoning_model
    return rules, examples, schema_for(field), model, temperature, longest, think, readings


def read(agent, text: str, sent: date) -> list:
    """The promises in one note, by the configured setup. Errors give none."""
    from . import eval_commitments as ev

    rules, examples, schema, model, temperature, longest, think, readings = _setup(agent.cfg)
    options = {"temperature": temperature, "num_ctx": agent.cfg.num_ctx, "num_predict": longest}
    attempts = [
        read_note(agent.chat, agent.cfg.host, model, text, sent, examples=examples, think=think,
                  options=options, keep_alive=agent.cfg.keep_alive, timeout=agent.cfg.timeout_seconds,
                  rules=rules, schema=schema)
        for _ in range(readings)
    ]
    reading = ev.vote(attempts) if readings > 1 else attempts[0]
    if reading.error:
        log.warning("promise reading failed: %s", reading.error[:120])
        return []
    if [p.kind for p in reading.promises] == ["ask"]:
        return [Promise(kind="ask", what=text[:60])]
    return reading.promises


# --- offers ------------------------------------------------------------------


def _remind_on(promise: Promise) -> Optional[date]:
    """The day a yes would set the reminder for, or None if yes cannot set it."""
    if promise.kind not in SETTABLE or promise.due is None:
        return None
    return promise.due + timedelta(days=1) if promise.kind == "owed" else promise.due


def _reminder_text(promise: Promise) -> str:
    who = promise.who.strip()
    if promise.kind == "owed":
        return f"check whether {who or 'they'} came through: {promise.what}"
    if promise.conditional:
        return f"check whether it's time to {promise.what}"
    if who and who.lower() not in ("me", "myself", "self"):
        return f"{promise.what} (for {who})"
    return promise.what


def _line(promise: Promise) -> str:
    if promise.kind == "ask":
        return f"I read that note two ways. Is there something to remind you of? If so, send remind and the day."
    text = offer(promise)
    if promise.kind == "unclear" or _remind_on(promise) is None:
        text += " Send remind and the day if you want one."
    return text


def process(agent, now: datetime) -> int:
    """Read every queued note and put one offer message in the outbox for each
    note with a promise. Returns the number of messages sent. Run by the scheduler."""
    if agent.cfg.promise_setup.strip().lower() == "off":
        return 0
    queued = list(agent.state.get(QUEUE_KEY, []) or [])
    if not queued:
        return 0
    agent.state.set(**{QUEUE_KEY: []})  # taken first: a crash must not loop on one note
    sent = 0
    for item in queued:
        try:
            promises = read(agent, item["text"], date.fromisoformat(item["sent"]))
        except (OSError, ValueError, KeyError, llm.ModelError) as exc:
            log.warning("promise spotting skipped a note: %s", exc)
            continue
        if not promises:
            continue
        offers = list(agent.state.get(OFFERS_KEY, []) or []) if sent else []
        lines = []
        for promise in promises:
            number = len(offers) + 1
            remind = _remind_on(promise)
            offers.append({
                "n": number,
                "text": _reminder_text(promise),
                "due": remind.isoformat() if remind else "",
            })
            lines.append(f"{number}. {_line(promise)}")
        agent.state.set(**{OFFERS_KEY: offers})
        settable = [o for o in offers if o["due"]]
        tail = ""
        if settable:
            them = "it" if len(settable) == 1 else "them"
            pick = ", yes 1 to pick" if len(settable) > 1 else ""
            tail = f"\n\n{agent.voice.say('offer_tail', them=them, pick=pick)}"
        message = f"{agent.voice.say('offer_head')}\n" + "\n".join(lines) + tail
        agent.outbox.put("offer", message, now)
        sent += 1
    return sent


def answer(agent, kind: str, numbers: list) -> llm.Reply:
    """Carry out a yes or a no to the latest offers."""
    offers = list(agent.state.get(OFFERS_KEY, []) or [])
    if not offers:
        return llm.Reply(text=agent.voice.say("no_offers"), label=kind)
    if kind == "no":
        agent.state.set(**{OFFERS_KEY: []})
        return llm.Reply(text=agent.voice.say("offer_dropped"), label="no")
    if agent.state.paused:
        return llm.Reply(text=agent.voice.say("paused"), label="yes")

    by_number = {o["n"]: o for o in offers}
    chosen = [by_number[n] for n in numbers if n in by_number] if numbers else [o for o in offers if o["due"]]
    unknown = [n for n in numbers if n not in by_number]
    undated = [o["n"] for o in chosen if not o["due"]]
    chosen = [o for o in chosen if o["due"]]
    if not chosen:
        problems = []
        if unknown:
            problems.append(f"No offer numbered {', '.join(map(str, unknown))}.")
        if undated:
            problems.append(f"{', '.join(map(str, undated))} has no day: send remind and the day.")
        return llm.Reply(text=" ".join(problems) or agent.voice.say("no_offers"), label="yes")

    set_lines = []
    try:
        for item in chosen:
            due = date.fromisoformat(item["due"])
            actions.save_capture(agent.guard, item["text"], agent.now(), kind="reminder", due=due)
            set_lines.append(f"- {due:%a} {due.day} {due:%b}: {item['text']}")
    except actions.GuardError as exc:
        return llm.Reply(text=f"Not saved. {exc}", label="error")
    remaining = [o for o in offers if o not in chosen]
    agent.state.set(**{OFFERS_KEY: remaining if numbers else []})
    synced = agent._sync_queue(f"{agent.cfg.name}: queue +{len(chosen)} (reminder)")
    text = agent.voice.say("offer_set") + "\n" + "\n".join(set_lines) + synced
    if unknown:
        text += f"\nNo offer numbered {', '.join(map(str, unknown))}."
    if undated:
        text += f"\n{', '.join(map(str, undated))} has no day: send remind and the day."
    return llm.Reply(text=text, label="yes")
