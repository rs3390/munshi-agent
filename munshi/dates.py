"""Finds a due date in a message, in plain code.

Date arithmetic is not left to a small model. This recognises the common
ways of naming a day; anything else returns None.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Optional

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}
_MONTH_WORD = "|".join(sorted(_MONTHS, key=len, reverse=True))


def _future(year: int, month: int, day: int, today: date) -> Optional[date]:
    """A day and month with no year means the next time that date comes round."""
    try:
        candidate = date(year, month, day)
    except ValueError:
        return None
    if candidate < today:
        try:
            candidate = date(year + 1, month, day)
        except ValueError:
            return None
    return candidate


_DAY_NAMES = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sunday": 6,
}
# "sat" and "sun" are everyday words, so they count only after one of these.
_SHORT_WEEKEND = r"(?:by|on|this|next|before|till|until|for) (sat|sun)\b"
_DAY_WORD = "|".join(sorted(_DAY_NAMES, key=len, reverse=True))


def _next_weekday(index: int, today: date) -> date:
    ahead = (index - today.weekday()) % 7
    return today + timedelta(days=ahead or 7)  # "Friday" said on a Friday means next week's


def _weekday_in_next_week(index: int, today: date) -> date:
    """"next tuesday": the Tuesday of the following week (weeks start Monday)."""
    monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
    return monday + timedelta(days=index)


def _day_of_month(day: int, today: date) -> Optional[date]:
    """"the 30th": the next time that day of the month comes round."""
    year, month = today.year, today.month
    for _ in range(13):
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = None
        if candidate and candidate >= today:
            return candidate
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return None


def _named_weekday(lowered: str):
    """(index, had_next, had_before) for the first weekday named, or None."""
    alone = re.fullmatch(r"\s*(sat|sun)\s*", lowered)
    if alone:
        return (5 if alone.group(1) == "sat" else 6), False, False
    match = re.search(r"\b(next |before )?(%s)\b" % _DAY_WORD, lowered)
    short = re.search(_SHORT_WEEKEND, lowered)
    if short and (not match or short.start() < match.start()):
        lead = lowered[short.start():short.end()].split()[0]
        return (5 if short.group(1) == "sat" else 6), lead == "next", lead == "before"
    if not match:
        return None
    lead = (match.group(1) or "").strip()
    return _DAY_NAMES[match.group(2)], lead == "next", lead == "before"


def find_due_date(text: str, today: date) -> Optional[date]:
    """The date rules are the founder's, set in the brain's agent/evals/commitments.md."""
    lowered = text.lower()

    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", lowered)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            return None

    if re.search(r"\bday after tomorrow\b", lowered):
        return today + timedelta(days=2)
    if re.search(r"\b(tomorrow|tmrw|tmr)\b", lowered):
        return today + timedelta(days=1)
    if re.search(r"\b(today|tonight|eod|end of (the )?day|this (morning|afternoon|evening))\b", lowered):
        return today

    in_days = re.search(r"\bin (\d{1,3}) days?\b", lowered)
    if in_days:
        return today + timedelta(days=int(in_days.group(1)))
    in_weeks = re.search(r"\bin (\d{1,2}) (weeks?|wks?)\b", lowered)
    if in_weeks:
        return today + timedelta(weeks=int(in_weeks.group(1)))
    if re.search(r"\bin a week\b|\bnext (week|wk)\b", lowered):
        return today + timedelta(days=7)
    if re.search(r"\b(this (week|wk)|end of (the )?week|eow)\b", lowered):
        # Friday of this week; said at the weekend, the weekend itself.
        return today + timedelta(days=4 - today.weekday()) if today.weekday() <= 4 else today

    named = _named_weekday(lowered)
    if named:
        index, had_next, had_before = named
        day = _weekday_in_next_week(index, today) if had_next else _next_weekday(index, today)
        return day - timedelta(days=1) if had_before else day

    day_month = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)? (?:of )?(%s)\b" % _MONTH_WORD, lowered)
    if day_month:
        return _future(today.year, _MONTHS[day_month.group(2)], int(day_month.group(1)), today)
    month_day = re.search(r"\b(%s) (\d{1,2})(?:st|nd|rd|th)?\b" % _MONTH_WORD, lowered)
    if month_day:
        return _future(today.year, _MONTHS[month_day.group(1)], int(month_day.group(2)), today)

    the_nth = re.search(r"\b(?:the |by |on )(\d{1,2})(st|nd|rd|th)\b", lowered)
    if the_nth:
        return _day_of_month(int(the_nth.group(1)), today)

    return None


def parse_iso(value: str) -> Optional[date]:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


# --- times of day (added 2026-11-22) -----------------------------------------
#
# A reminder may carry a time: "at 5pm", "17:30", "in 2 hours", "tonight". With
# a time and no day, it means today if the time is still ahead, else tomorrow.
# A bare "at 5" means 5pm: hours 1 to 7 are read as afternoon or evening.

_CLOCK = re.compile(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)(?=\W|$)")
# 17:30 anywhere; 17.30 only after "at", so "version 1.10" is not a time.
_HHMM = re.compile(r"(?:(?<![\d.])([01]?\d|2[0-3]):([0-5]\d)|\bat ([01]?\d|2[0-3])\.([0-5]\d))\b")
_BARE_AT = re.compile(r"\bat (\d{1,2})\b(?![:.]\d)(?!\s*(?:am|pm|a\.m|p\.m|st|nd|rd|th|%s))" % _MONTH_WORD)
_IN_HOURS = re.compile(r"\bin (\d{1,2}|an?|half an?) (hours?|hrs?|minutes?|mins?)\b")
_PARTS = (
    (r"\bnoon\b|\bmidday\b", time(12, 0)),
    (r"\btonight\b", time(20, 0)),
    (r"\bevening\b", time(18, 0)),
    (r"\bafternoon\b", time(15, 0)),
    (r"\bmorning\b", time(9, 0)),
)


def _clock_time(lowered: str) -> Optional[time]:
    match = _CLOCK.search(lowered)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        if not 1 <= hour <= 12 or minute > 59:
            return None
        if match.group(3).startswith("p") and hour != 12:
            hour += 12
        if match.group(3).startswith("a") and hour == 12:
            hour = 0
        return time(hour, minute)
    match = _HHMM.search(lowered)
    if match:
        hour, minute = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        # "5:30" is half past five in the evening; "05:30" is the morning.
        return time(int(hour) + 12 if len(hour) == 1 and 1 <= int(hour) <= 7 else int(hour), int(minute))
    match = _BARE_AT.search(lowered)
    if match and 1 <= int(match.group(1)) <= 12:
        hour = int(match.group(1))
        return time(hour + 12 if hour <= 7 else hour, 0)
    for pattern, moment in _PARTS:
        if re.search(pattern, lowered):
            return moment
    return None


def find_due_time(text: str, now: datetime) -> Optional[datetime]:
    """The moment a reminder names, to the minute, or None when it names no time."""
    lowered = text.lower()
    relative = _IN_HOURS.search(lowered)
    if relative:
        amount, unit = relative.group(1), relative.group(2)
        count = 0.5 if amount.startswith("half") else 1 if amount in ("a", "an") else int(amount)
        delta = timedelta(hours=count) if unit.startswith("h") else timedelta(minutes=count)
        return (now + delta).replace(second=0, microsecond=0)
    at = _clock_time(lowered)
    if at is None:
        return None
    day = find_due_date(text, now.date())
    if day is None:
        day = now.date() if at > now.time() else now.date() + timedelta(days=1)
    return datetime.combine(day, at)


def find_due(text: str, now: datetime) -> tuple:
    """(day, time) a message names: both, a day alone, or (None, None)."""
    moment = find_due_time(text, now)
    if moment is not None:
        return moment.date(), moment.time()
    return find_due_date(text, now.date()), None


def due_field(day: Optional[date], at: Optional[time] = None) -> str:
    """The due field of a queue line: -, YYYY-MM-DD, or YYYY-MM-DD HH:MM."""
    if day is None:
        return "-"
    return f"{day.isoformat()} {at:%H:%M}" if at else day.isoformat()


def parse_due_field(value: str) -> tuple:
    """(day, time) from a due field; (None, None) for - or anything malformed."""
    match = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})(?: (\d{2}):(\d{2}))?\s*", value or "")
    if not match:
        return None, None
    try:
        day = date.fromisoformat(match.group(1))
        at = time(int(match.group(2)), int(match.group(3))) if match.group(2) else None
    except ValueError:
        return None, None
    return day, at


def say_due(day: Optional[date], at: Optional[time] = None) -> str:
    """How a due date reads in a message: Fri 27 Nov, or Fri 27 Nov 17:00."""
    if day is None:
        return "no date"
    return f"{day:%a %-d %b}" + (f" {at:%H:%M}" if at else "")
