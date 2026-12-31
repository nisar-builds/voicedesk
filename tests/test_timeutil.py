"""Karachi <-> UTC conversions.

Asia/Karachi is UTC+5 with no DST in force, so every expectation here is the
local time minus five hours. The point of the tests is not the arithmetic but
that the conversion happens at all — a naive `datetime.combine` would leave
the value five hours out, silently.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.domain.timeutil import format_local, local_date, local_time, to_local, to_utc
from tests.factories import KARACHI, utc


def test_local_five_pm_is_noon_utc() -> None:
    assert to_utc(dt.date(2027, 1, 6), dt.time(17, 0), KARACHI) == utc(2027, 1, 6, 12, 0)


def test_local_nine_am_is_four_am_utc() -> None:
    assert to_utc(dt.date(2027, 1, 6), dt.time(9, 0), KARACHI) == utc(2027, 1, 6, 4, 0)


def test_early_morning_local_is_previous_utc_day() -> None:
    """04:00 in Karachi is 23:00 the day before in UTC.

    This is the case that breaks naive code: the UTC *date* is not the local
    date, so anything that groups bookings by `starts_at.date()` reports the
    wrong day for the first five hours of every morning.
    """
    moment = to_utc(dt.date(2027, 1, 6), dt.time(4, 0), KARACHI)
    assert moment == utc(2027, 1, 5, 23, 0)
    assert moment.date() == dt.date(2027, 1, 5)  # the UTC day
    assert local_date(moment, KARACHI) == dt.date(2027, 1, 6)  # the day the clinic means


def test_round_trip_preserves_wall_clock() -> None:
    for hour in range(24):
        clock = dt.time(hour, 30)
        moment = to_utc(dt.date(2027, 3, 23), clock, KARACHI)
        assert local_time(moment, KARACHI) == clock
        assert local_date(moment, KARACHI) == dt.date(2027, 3, 23)


def test_to_local_returns_aware_local_datetime() -> None:
    local = to_local(utc(2027, 1, 6, 12, 0), KARACHI)
    assert (local.hour, local.minute) == (17, 0)
    assert local.utcoffset() == dt.timedelta(hours=5)


def test_to_local_rejects_naive_input() -> None:
    with pytest.raises(ValueError, match="aware"):
        to_local(dt.datetime(2027, 1, 6, 12, 0), KARACHI)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (utc(2027, 1, 6, 12, 0), "Wed 06 Jan, 5:00 pm"),
        (utc(2027, 1, 6, 4, 0), "Wed 06 Jan, 9:00 am"),
        (utc(2027, 1, 6, 7, 0), "Wed 06 Jan, 12:00 pm"),
        (utc(2027, 1, 5, 19, 0), "Wed 06 Jan, 12:00 am"),
    ],
)
def test_format_local_is_speakable(moment: dt.datetime, expected: str) -> None:
    assert format_local(moment, KARACHI) == expected
