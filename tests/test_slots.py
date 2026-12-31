"""Slot calculation: opening hours, the Friday break, durations, clashes."""

from __future__ import annotations

import datetime as dt

import pytest

from app.domain.slots import (
    Busy,
    OpenWindow,
    RecurringBreakWindow,
    Schedule,
    free_slots,
    local_open_windows,
    overlaps,
    within_opening_hours,
)
from app.domain.timeutil import local_time
from tests.factories import (
    FRI,
    KARACHI,
    MON,
    SAT,
    SUN,
    WED,
    clinic_schedule,
    karachi,
    t,
)

# 2027-01-06 is a Wednesday, 2027-01-08 a Friday, 2027-01-09 a Saturday,
# 2027-01-10 a Sunday.
WEDNESDAY = dt.date(2027, 1, 6)
FRIDAY = dt.date(2027, 1, 8)
SATURDAY = dt.date(2027, 1, 9)
SUNDAY = dt.date(2027, 1, 10)

LAST_YEAR = karachi(2026, 1, 1, 0, 0)  # a `now` far enough back to never filter


def _local_starts(slots, tz=KARACHI) -> list[dt.time]:
    return [local_time(s.start, tz) for s in slots]


# ---------------------------------------------------------------------------
# Opening hours
# ---------------------------------------------------------------------------


def test_weekday_dates_are_what_the_tests_assume() -> None:
    """Guard the fixtures themselves: a wrong weekday would hide real failures."""
    assert WEDNESDAY.weekday() == WED
    assert FRIDAY.weekday() == FRI
    assert SATURDAY.weekday() == SAT
    assert SUNDAY.weekday() == SUN


def test_a_normal_day_is_one_window() -> None:
    windows = local_open_windows(clinic_schedule(), WEDNESDAY)
    assert [(w.opens_at, w.closes_at) for w in windows] == [(t(9), t(19))]


def test_a_closed_weekday_has_no_windows() -> None:
    # The default fixture opens Monday to Friday only.
    assert local_open_windows(clinic_schedule(), SATURDAY) == []
    assert local_open_windows(clinic_schedule(), SUNDAY) == []


def test_a_holiday_closes_an_otherwise_open_day() -> None:
    schedule = clinic_schedule(holidays=frozenset({WEDNESDAY}))
    assert local_open_windows(schedule, WEDNESDAY) == []
    assert local_open_windows(schedule, WEDNESDAY + dt.timedelta(days=1)) != []


def test_split_shifts_are_two_windows() -> None:
    schedule = Schedule(
        tz=KARACHI,
        opening_hours=(
            OpenWindow(WED, t(9), t(13)),
            OpenWindow(WED, t(17), t(21)),
        ),
    )
    windows = local_open_windows(schedule, WEDNESDAY)
    assert [(w.opens_at, w.closes_at) for w in windows] == [(t(9), t(13)), (t(17), t(21))]


# ---------------------------------------------------------------------------
# The Friday prayer break
# ---------------------------------------------------------------------------


def test_jummah_break_splits_friday_in_two() -> None:
    windows = local_open_windows(clinic_schedule(), FRIDAY)
    assert [(w.opens_at, w.closes_at) for w in windows] == [
        (t(9), t(12, 45)),
        (t(14, 15), t(19)),
    ]


def test_jummah_break_does_not_touch_other_days() -> None:
    assert [
        (w.opens_at, w.closes_at) for w in local_open_windows(clinic_schedule(), WEDNESDAY)
    ] == [(t(9), t(19))]


def test_no_friday_slot_starts_or_runs_inside_the_break() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=FRIDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    for slot in slots:
        start = local_time(slot.start, KARACHI)
        end = local_time(slot.end, KARACHI)
        assert not (start < t(14, 15) and end > t(12, 45)), (
            f"slot {start}-{end} overlaps the Jummah break"
        )


def test_last_slot_before_the_break_must_finish_before_it() -> None:
    """A 20-minute consultation cannot start at 12:30 and run into 12:50."""
    slots = free_slots(
        schedule=clinic_schedule(),
        day=FRIDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    morning = [s for s in _local_starts(slots) if s < t(12, 45)]
    assert morning[-1] == t(12, 15)  # 12:15-12:35 fits; 12:30-12:50 does not


def test_first_slot_after_the_break_is_on_the_grid() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=FRIDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    afternoon = [s for s in _local_starts(slots) if s >= t(14, 15)]
    assert afternoon[0] == t(14, 15)
    assert afternoon[1] == t(14, 30)


def test_a_break_covering_the_whole_day_leaves_nothing() -> None:
    schedule = clinic_schedule(breaks=(RecurringBreakWindow(FRI, t(8), t(20), "stocktake"),))
    assert local_open_windows(schedule, FRIDAY) == []


# ---------------------------------------------------------------------------
# Durations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("duration", "last_start"),
    [
        (10, t(18, 45)),  # 18:45-18:55
        (15, t(18, 45)),  # 18:45-19:00, exactly to closing
        (20, t(18, 30)),  # 18:45 would end 19:05
        (40, t(18, 15)),
        (90, t(17, 30)),
    ],
)
def test_the_whole_service_must_fit_before_closing(duration: int, last_start: dt.time) -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=duration,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    assert _local_starts(slots)[-1] == last_start


def test_slot_length_follows_the_service() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=40,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    assert all(s.end - s.start == dt.timedelta(minutes=40) for s in slots)


def test_a_service_longer_than_the_window_yields_nothing() -> None:
    schedule = Schedule(tz=KARACHI, opening_hours=(OpenWindow(WED, t(9), t(10)),))
    assert (
        free_slots(
            schedule=schedule,
            day=WEDNESDAY,
            duration_minutes=120,
            practitioner_ids=[1],
            now=LAST_YEAR,
        )
        == []
    )


def test_zero_duration_is_rejected() -> None:
    with pytest.raises(ValueError, match="duration_minutes"):
        free_slots(
            schedule=clinic_schedule(),
            day=WEDNESDAY,
            duration_minutes=0,
            practitioner_ids=[1],
            now=LAST_YEAR,
        )


# ---------------------------------------------------------------------------
# Clashes with existing bookings
# ---------------------------------------------------------------------------


def test_back_to_back_is_not_an_overlap() -> None:
    first_end = karachi(2027, 1, 6, 9, 20)
    assert not overlaps(
        karachi(2027, 1, 6, 9, 0),
        first_end,
        first_end,
        karachi(2027, 1, 6, 9, 40),
    )


def test_a_one_minute_straddle_is_an_overlap() -> None:
    assert overlaps(
        karachi(2027, 1, 6, 9, 0),
        karachi(2027, 1, 6, 9, 20),
        karachi(2027, 1, 6, 9, 19),
        karachi(2027, 1, 6, 9, 39),
    )


def test_a_booking_removes_every_slot_it_touches() -> None:
    busy = [
        Busy(
            practitioner_id=1,
            start=karachi(2027, 1, 6, 10, 0),
            end=karachi(2027, 1, 6, 10, 20),
        )
    ]
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        busy=busy,
        now=LAST_YEAR,
    )
    starts = _local_starts(slots)
    # A 20-minute service against a 10:00-10:20 booking: every candidate whose
    # own 20 minutes touch that window is gone, not just the 10:00 one.
    assert t(9, 30) in starts  # 09:30-09:50, clear
    assert t(9, 45) not in starts  # 09:45-10:05 runs into it
    assert t(10, 0) not in starts
    assert t(10, 15) not in starts  # 10:15-10:35 starts inside it
    assert t(10, 30) in starts  # 10:30-10:50, clear
    # Candidates stay on the clock grid, so the booking's 10:20 end is not
    # itself offered as a start.
    assert t(10, 20) not in starts


def test_a_slot_ending_exactly_when_a_booking_starts_survives() -> None:
    busy = [
        Busy(
            practitioner_id=1,
            start=karachi(2027, 1, 6, 10, 0),
            end=karachi(2027, 1, 6, 10, 20),
        )
    ]
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=15,
        practitioner_ids=[1],
        busy=busy,
        now=LAST_YEAR,
    )
    starts = _local_starts(slots)
    assert t(9, 45) in starts  # 09:45-10:00 ends as the booking begins
    assert t(10, 0) not in starts
    assert t(10, 30) in starts  # the booking ends 10:20; 10:30 is the next grid point


def test_another_practitioner_is_still_free() -> None:
    busy = [
        Busy(
            practitioner_id=1,
            start=karachi(2027, 1, 6, 10, 0),
            end=karachi(2027, 1, 6, 10, 20),
        )
    ]
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1, 2],
        busy=busy,
        now=LAST_YEAR,
    )
    ten = next(s for s in slots if local_time(s.start, KARACHI) == t(10, 0))
    assert ten.practitioner_ids == (2,)
    nine = next(s for s in slots if local_time(s.start, KARACHI) == t(9, 0))
    assert nine.practitioner_ids == (1, 2)


def test_a_fully_booked_day_offers_nothing() -> None:
    busy = [
        Busy(
            practitioner_id=1,
            start=karachi(2027, 1, 6, 9, 0),
            end=karachi(2027, 1, 6, 19, 0),
        )
    ]
    assert (
        free_slots(
            schedule=clinic_schedule(),
            day=WEDNESDAY,
            duration_minutes=20,
            practitioner_ids=[1],
            busy=busy,
            now=LAST_YEAR,
        )
        == []
    )


def test_bookings_for_unknown_practitioners_are_ignored() -> None:
    busy = [
        Busy(
            practitioner_id=99,
            start=karachi(2027, 1, 6, 10, 0),
            end=karachi(2027, 1, 6, 10, 20),
        )
    ]
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        busy=busy,
        now=LAST_YEAR,
    )
    assert t(10, 0) in _local_starts(slots)


def test_no_practitioners_means_no_slots() -> None:
    assert (
        free_slots(
            schedule=clinic_schedule(),
            day=WEDNESDAY,
            duration_minutes=20,
            practitioner_ids=[],
            now=LAST_YEAR,
        )
        == []
    )


# ---------------------------------------------------------------------------
# The past, and lead time
# ---------------------------------------------------------------------------


def test_slots_in_the_past_are_not_offered() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=karachi(2027, 1, 6, 14, 0),
    )
    assert _local_starts(slots)[0] == t(14, 0)


def test_lead_time_pushes_the_first_slot_out() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=karachi(2027, 1, 6, 14, 0),
        lead_minutes=30,
    )
    assert _local_starts(slots)[0] == t(14, 30)


def test_a_past_day_offers_nothing() -> None:
    assert (
        free_slots(
            schedule=clinic_schedule(),
            day=WEDNESDAY,
            duration_minutes=20,
            practitioner_ids=[1],
            now=karachi(2027, 1, 20, 9, 0),
        )
        == []
    )


def test_now_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="aware"):
        free_slots(
            schedule=clinic_schedule(),
            day=WEDNESDAY,
            duration_minutes=20,
            practitioner_ids=[1],
            now=dt.datetime(2027, 1, 6, 9, 0),
        )


# ---------------------------------------------------------------------------
# Narrowing by time of day
# ---------------------------------------------------------------------------


def test_time_range_keeps_only_matching_starts() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
        time_range=(t(17), t(19)),
    )
    starts = _local_starts(slots)
    assert starts[0] == t(17, 0)
    assert all(t(17) <= s < t(19) for s in starts)


def test_time_range_upper_bound_is_exclusive() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
        time_range=(t(17), t(18)),
    )
    assert _local_starts(slots)[-1] == t(17, 45)


def test_a_slot_may_run_past_the_requested_range() -> None:
    """ "Something around six" is about the start, not the finish."""
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=40,
        practitioner_ids=[1],
        now=LAST_YEAR,
        time_range=(t(18), t(18, 30)),
    )
    assert _local_starts(slots) == [t(18, 0), t(18, 15)]
    assert local_time(slots[-1].end, KARACHI) == t(18, 55)


# ---------------------------------------------------------------------------
# Karachi time end to end
# ---------------------------------------------------------------------------


def test_slots_are_returned_as_utc_instants() -> None:
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    first = slots[0]
    assert first.start == dt.datetime(2027, 1, 6, 4, 0, tzinfo=dt.UTC)  # 09:00 PKT
    assert first.start.tzinfo is dt.UTC


def test_a_karachi_day_is_not_a_utc_day() -> None:
    """A 09:00 Karachi opening is 04:00 UTC; an evening slot is still the same
    local day even though UTC has not yet reached it."""
    slots = free_slots(
        schedule=clinic_schedule(),
        day=WEDNESDAY,
        duration_minutes=20,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    assert all(s.start.date() == dt.date(2027, 1, 6) for s in slots)
    assert all(local_time(s.start, KARACHI) >= t(9) for s in slots)


def test_a_window_crossing_utc_midnight_still_works() -> None:
    """Open 04:00-06:00 local is 23:00-01:00 UTC, spanning two UTC dates."""
    schedule = Schedule(tz=KARACHI, opening_hours=(OpenWindow(WED, t(4), t(6)),))
    slots = free_slots(
        schedule=schedule,
        day=WEDNESDAY,
        duration_minutes=30,
        practitioner_ids=[1],
        now=LAST_YEAR,
    )
    assert _local_starts(slots)[0] == t(4, 0)
    assert slots[0].start == dt.datetime(2027, 1, 5, 23, 0, tzinfo=dt.UTC)
    assert {s.start.date() for s in slots} == {dt.date(2027, 1, 5), dt.date(2027, 1, 6)}


# ---------------------------------------------------------------------------
# within_opening_hours — used by the booking rules in Phase 2
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start_hour", "start_minute", "duration", "expected"),
    [
        (9, 0, 20, True),
        (18, 40, 20, True),  # 18:40-19:00, exactly to closing
        (18, 50, 20, False),  # runs past closing
        (8, 50, 20, False),  # starts before opening
        (19, 0, 20, False),  # after closing
    ],
)
def test_within_opening_hours_on_a_normal_day(
    start_hour: int, start_minute: int, duration: int, expected: bool
) -> None:
    start = karachi(2027, 1, 6, start_hour, start_minute)
    end = start + dt.timedelta(minutes=duration)
    assert within_opening_hours(clinic_schedule(), start, end) is expected


@pytest.mark.parametrize(
    ("start_hour", "start_minute", "expected"),
    [
        (12, 0, True),  # 12:00-12:20, before the break
        (12, 40, False),  # 12:40-13:00, into the break
        (13, 0, False),  # inside the break
        (14, 0, False),  # 14:00-14:20 straddles the end of the break
        (14, 15, True),  # exactly as the clinic reopens
    ],
)
def test_within_opening_hours_respects_the_friday_break(
    start_hour: int, start_minute: int, expected: bool
) -> None:
    start = karachi(2027, 1, 8, start_hour, start_minute)
    end = start + dt.timedelta(minutes=20)
    assert within_opening_hours(clinic_schedule(), start, end) is expected


def test_within_opening_hours_rejects_a_closed_day() -> None:
    start = karachi(2027, 1, 10, 11, 0)  # Sunday
    assert not within_opening_hours(clinic_schedule(), start, start + dt.timedelta(minutes=20))


def test_within_opening_hours_rejects_a_holiday() -> None:
    schedule = clinic_schedule(holidays=frozenset({WEDNESDAY}))
    start = karachi(2027, 1, 6, 11, 0)
    assert not within_opening_hours(schedule, start, start + dt.timedelta(minutes=20))


def test_within_opening_hours_uses_the_local_day_not_the_utc_one() -> None:
    """A 09:00 Karachi appointment is 04:00 UTC on the same date here, but the
    check must key off the local date or an early-morning booking would be
    tested against the wrong weekday."""
    schedule = Schedule(tz=KARACHI, opening_hours=(OpenWindow(MON, t(4), t(6)),))
    monday = dt.date(2027, 1, 4)
    assert monday.weekday() == MON
    start = karachi(2027, 1, 4, 4, 30)
    assert start.date() == dt.date(2027, 1, 3)  # Sunday, in UTC
    assert within_opening_hours(schedule, start, start + dt.timedelta(minutes=30))
