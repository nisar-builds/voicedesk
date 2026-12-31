"""Slot calculation.

Pure functions over plain dataclasses — no ORM, no session, no clock of their
own. ``now`` is always passed in, so every rule here is testable to the minute.

The model is:

1. A weekday has zero or more **open windows** (local wall clock).
2. **Recurring breaks** are cut out of those windows (the Friday Jummah break).
3. **Holidays** remove a whole local day.
4. Candidate starts are laid on a granularity grid inside what is left.
5. A candidate survives if the whole service fits before the window closes, it
   does not overlap one of that practitioner's live bookings, and it is not in
   the past.

Windows never cross midnight; the ``opens_at < closes_at`` check constraint on
``opening_hours`` enforces that, which is what lets steps 1-2 work on plain
``time`` values.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from app.domain.timeutil import local_date, to_utc

__all__ = [
    "Busy",
    "LocalWindow",
    "OpenWindow",
    "RecurringBreakWindow",
    "Schedule",
    "Slot",
    "free_slots",
    "local_open_windows",
    "open_windows_utc",
    "overlaps",
    "within_opening_hours",
]


@dataclass(frozen=True, slots=True)
class OpenWindow:
    """An open window on one weekday, in local wall clock."""

    weekday: int  # Monday 0 ... Sunday 6, matching date.weekday()
    opens_at: dt.time
    closes_at: dt.time


@dataclass(frozen=True, slots=True)
class RecurringBreakWindow:
    """A weekly closure inside opening hours, in local wall clock."""

    weekday: int
    starts_at: dt.time
    ends_at: dt.time
    reason: str = ""


@dataclass(frozen=True, slots=True)
class LocalWindow:
    """A bookable stretch of one local day, after breaks are cut out."""

    opens_at: dt.time
    closes_at: dt.time


@dataclass(frozen=True, slots=True)
class Busy:
    """An existing appointment that blocks a practitioner. UTC."""

    practitioner_id: int
    start: dt.datetime
    end: dt.datetime


@dataclass(frozen=True, slots=True)
class Slot:
    """A bookable start time and the practitioners free for it. UTC."""

    start: dt.datetime
    end: dt.datetime
    practitioner_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Schedule:
    """Everything about when a business is open."""

    tz: ZoneInfo
    opening_hours: tuple[OpenWindow, ...] = ()
    breaks: tuple[RecurringBreakWindow, ...] = ()
    holidays: frozenset[dt.date] = field(default_factory=frozenset)

    def is_holiday(self, day: dt.date) -> bool:
        return day in self.holidays


# ---------------------------------------------------------------------------
# Interval helpers
# ---------------------------------------------------------------------------


def overlaps(
    a_start: dt.datetime, a_end: dt.datetime, b_start: dt.datetime, b_end: dt.datetime
) -> bool:
    """Half-open overlap: touching at an endpoint is not an overlap.

    A 09:00-09:20 appointment and a 09:20-09:40 one are back to back, not a
    clash. This matches the Postgres ``tstzrange(start, end) &&`` constraint,
    which is half-open too — the two layers must agree or one will reject what
    the other allowed.
    """
    return a_start < b_end and b_start < a_end


def _minutes(clock: dt.time) -> int:
    return clock.hour * 60 + clock.minute


def _time_from_minutes(total: int) -> dt.time:
    return dt.time(hour=total // 60, minute=total % 60)


def _subtract(window: tuple[int, int], cuts: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Remove ``cuts`` from ``window``; all values are minutes from midnight."""
    pieces = [window]
    for cut_start, cut_end in sorted(cuts):
        next_pieces: list[tuple[int, int]] = []
        for start, end in pieces:
            if cut_end <= start or cut_start >= end:
                next_pieces.append((start, end))  # no intersection
                continue
            if start < cut_start:
                next_pieces.append((start, cut_start))
            if cut_end < end:
                next_pieces.append((cut_end, end))
        pieces = next_pieces
    return [p for p in pieces if p[1] > p[0]]


# ---------------------------------------------------------------------------
# Opening hours
# ---------------------------------------------------------------------------


def local_open_windows(schedule: Schedule, day: dt.date) -> list[LocalWindow]:
    """Bookable local windows on ``day``, with breaks cut out.

    Returns an empty list on a holiday or a day the business does not open.
    """
    if schedule.is_holiday(day):
        return []

    weekday = day.weekday()
    cuts = [
        (_minutes(b.starts_at), _minutes(b.ends_at))
        for b in schedule.breaks
        if b.weekday == weekday
    ]

    windows: list[LocalWindow] = []
    for opening in sorted(
        (o for o in schedule.opening_hours if o.weekday == weekday),
        key=lambda o: o.opens_at,
    ):
        span = (_minutes(opening.opens_at), _minutes(opening.closes_at))
        for start, end in _subtract(span, cuts):
            windows.append(LocalWindow(_time_from_minutes(start), _time_from_minutes(end)))
    return windows


def open_windows_utc(schedule: Schedule, day: dt.date) -> list[tuple[dt.datetime, dt.datetime]]:
    """``local_open_windows`` converted to UTC instants."""
    return [
        (to_utc(day, w.opens_at, schedule.tz), to_utc(day, w.closes_at, schedule.tz))
        for w in local_open_windows(schedule, day)
    ]


def within_opening_hours(schedule: Schedule, start: dt.datetime, end: dt.datetime) -> bool:
    """Does ``start``-``end`` fit entirely inside one open window?

    Used by the booking rules to reject an appointment that straddles closing
    time or the prayer break, including one a caller named directly rather
    than picking from offered slots.
    """
    # A window never crosses local midnight, so any appointment that fits
    # inside one shares that window's local day. Looking at the start's own
    # local day is therefore complete — the UTC date may well differ (17:00 in
    # Karachi is 12:00 UTC, 04:00 is 23:00 the day before) which is exactly why
    # the day is taken from `local_date` and not from `start.date()`.
    day = local_date(start, schedule.tz)
    return any(
        window_start <= start and end <= window_end
        for window_start, window_end in open_windows_utc(schedule, day)
    )


# ---------------------------------------------------------------------------
# Slot search
# ---------------------------------------------------------------------------


def free_slots(
    *,
    schedule: Schedule,
    day: dt.date,
    duration_minutes: int,
    practitioner_ids: Sequence[int],
    busy: Iterable[Busy] = (),
    now: dt.datetime,
    granularity_minutes: int = 15,
    lead_minutes: int = 0,
    time_range: tuple[dt.time, dt.time] | None = None,
) -> list[Slot]:
    """Bookable slots on one local ``day``.

    Args:
        schedule: opening hours, breaks and holidays for the business.
        day: the *local* calendar day to search.
        duration_minutes: the service's length; the whole of it must fit.
        practitioner_ids: who may take this service. Order is preserved in the
            result so a caller's preferred practitioner stays first.
        busy: live bookings. Cancelled ones must be filtered out by the caller.
        now: the current instant, UTC-aware. Slots starting before
            ``now + lead_minutes`` are dropped.
        granularity_minutes: the grid candidate starts are laid on.
        lead_minutes: how far ahead the earliest bookable slot must be.
        time_range: keep only slots whose *local start time* falls in
            ``[from, to)``. A caller asking for "the evening" is asking about
            when the appointment begins, so a slot that starts inside the
            range but runs past it is kept.

    Returns:
        Slots in chronological order. Each carries every practitioner free for
        it, so the assistant can offer a time first and pick a person second.
    """
    if duration_minutes <= 0:
        raise ValueError("duration_minutes must be positive")
    if granularity_minutes <= 0:
        raise ValueError("granularity_minutes must be positive")
    if now.tzinfo is None:
        raise ValueError("free_slots() needs an aware `now`")
    if not practitioner_ids:
        return []

    earliest = now + dt.timedelta(minutes=lead_minutes)
    duration = dt.timedelta(minutes=duration_minutes)

    busy_by_practitioner: dict[int, list[Busy]] = {pid: [] for pid in practitioner_ids}
    for item in busy:
        if item.practitioner_id in busy_by_practitioner:
            busy_by_practitioner[item.practitioner_id].append(item)

    slots: list[Slot] = []
    for window in local_open_windows(schedule, day):
        window_end_utc = to_utc(day, window.closes_at, schedule.tz)

        for start_minutes in _grid(window, granularity_minutes):
            start_time = _time_from_minutes(start_minutes)
            if time_range is not None and not (time_range[0] <= start_time < time_range[1]):
                continue

            start = to_utc(day, start_time, schedule.tz)
            end = start + duration
            if end > window_end_utc:
                break  # the rest of this window is only shorter
            if start < earliest:
                continue

            free = tuple(
                pid
                for pid in practitioner_ids
                if not any(overlaps(start, end, b.start, b.end) for b in busy_by_practitioner[pid])
            )
            if free:
                slots.append(Slot(start=start, end=end, practitioner_ids=free))

    slots.sort(key=lambda s: s.start)
    return slots


def _grid(window: LocalWindow, granularity_minutes: int) -> list[int]:
    """Candidate start minutes inside ``window``, on the granularity grid.

    Starts are aligned to the local clock rather than to the window's own
    opening minute, so a clinic that reopens at 14:15 still offers :15/:30/:45
    rather than an off-grid 14:15/14:30 pair that drifts from the morning's
    times. The first grid point at or after the window opens is used.
    """
    start = _minutes(window.opens_at)
    end = _minutes(window.closes_at)
    first = -(-start // granularity_minutes) * granularity_minutes  # ceil
    return list(range(first, end, granularity_minutes))
