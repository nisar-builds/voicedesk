"""Small builders so slot tests read as schedules, not as plumbing."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from app.domain.slots import OpenWindow, RecurringBreakWindow, Schedule

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)

KARACHI = ZoneInfo("Asia/Karachi")

OPENS_AT = dt.time(9)
CLOSES_AT = dt.time(19)

JUMMAH = RecurringBreakWindow(
    weekday=FRI,
    starts_at=dt.time(12, 45),
    ends_at=dt.time(14, 15),
    reason="Jummah prayer",
)


def t(hour: int, minute: int = 0) -> dt.time:
    return dt.time(hour, minute)


def clinic_schedule(
    *,
    tz: ZoneInfo = KARACHI,
    weekdays: tuple[int, ...] = (MON, TUE, WED, THU, FRI),
    opens: dt.time = OPENS_AT,
    closes: dt.time = CLOSES_AT,
    breaks: tuple[RecurringBreakWindow, ...] = (JUMMAH,),
    holidays: frozenset[dt.date] = frozenset(),
) -> Schedule:
    """Open `weekdays` from `opens` to `closes`, with the Jummah break."""
    return Schedule(
        tz=tz,
        opening_hours=tuple(
            OpenWindow(weekday=d, opens_at=opens, closes_at=closes) for d in weekdays
        ),
        breaks=breaks,
        holidays=holidays,
    )


def utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> dt.datetime:
    return dt.datetime(year, month, day, hour, minute, tzinfo=dt.UTC)


def karachi(
    year: int,
    month: int,
    day: int,
    hour: int = 0,
    minute: int = 0,
    tz: ZoneInfo = KARACHI,
) -> dt.datetime:
    """A local Karachi wall-clock moment, as a UTC-aware instant."""
    return dt.datetime(year, month, day, hour, minute, tzinfo=tz).astimezone(dt.UTC)
