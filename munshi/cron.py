"""Five-field cron expressions: minute hour day-of-month month day-of-week.

Supports *, numbers, lists (1,3), ranges (1-5) and steps (*/15, 0-30/10).
Day of week runs 0-6 from Sunday; 7 is also Sunday. As in standard cron,
when both day fields are restricted, a day matching either one counts.
"""

from __future__ import annotations

from datetime import datetime

_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _field(spec: str, low: int, high: int) -> set:
    values = set()
    for part in spec.split(","):
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = int(step_text)
        if part == "*":
            start, end = low, high
        elif "-" in part:
            start, end = (int(x) for x in part.split("-", 1))
        else:
            start = end = int(part)
        if step < 1 or start < low or end > high or start > end:
            raise ValueError(f"out of range: {spec}")
        values.update(range(start, end + 1, step))
    return values


class Cron:
    def __init__(self, expression: str):
        fields = expression.split()
        if len(fields) != 5:
            raise ValueError(f"a schedule needs five fields, got {expression!r}")
        try:
            sets = [_field(f, lo, hi) for f, (lo, hi) in zip(fields, _RANGES)]
        except ValueError as error:
            raise ValueError(f"bad schedule {expression!r}: {error}") from None
        self.minutes, self.hours, self.days, self.months, weekdays = sets
        self.weekdays = {0 if d == 7 else d for d in weekdays}
        self.day_restricted = fields[2] != "*"
        self.weekday_restricted = fields[4] != "*"
        self.expression = expression

    def matches(self, when: datetime) -> bool:
        if when.minute not in self.minutes or when.hour not in self.hours or when.month not in self.months:
            return False
        day_ok = when.day in self.days
        weekday_ok = when.isoweekday() % 7 in self.weekdays
        if self.day_restricted and self.weekday_restricted:
            return day_ok or weekday_ok
        return day_ok and weekday_ok
