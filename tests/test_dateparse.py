"""Resolving what a caller said into a Karachi date and time.

`NOW` is Wednesday 6 January 2027 at 10:00 Karachi time, so every expectation
below can be read against a fixed week:

    Mon 4 | Tue 5 | **Wed 6** | Thu 7 | Fri 8 | Sat 9 | Sun 10 | Mon 11
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.domain.dateparse import DAY_PARTS, parse_day, parse_time_of_day, parse_when
from tests.factories import KARACHI, karachi

NOW = karachi(2027, 1, 6, 10, 0)
TODAY = dt.date(2027, 1, 6)


def day(text: str) -> dt.date | None:
    return parse_day(text, now=NOW, tz=KARACHI)


def when(text: str):
    return parse_when(text, now=NOW, tz=KARACHI)


# ---------------------------------------------------------------------------
# Relative days
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("today", TODAY),
        ("tonight", TODAY),
        ("aaj", TODAY),
        ("tomorrow", dt.date(2027, 1, 7)),
        ("tmrw", dt.date(2027, 1, 7)),
        ("day after tomorrow", dt.date(2027, 1, 8)),
        ("parso", dt.date(2027, 1, 8)),
        ("yesterday", dt.date(2027, 1, 5)),
        ("next week", dt.date(2027, 1, 13)),
    ],
)
def test_relative_words(said: str, expected: dt.date) -> None:
    assert day(said) == expected


def test_kal_resolves_forward() -> None:
    """Urdu "kal" is both yesterday and tomorrow; a booking call looks ahead."""
    assert day("kal") == dt.date(2027, 1, 7)


def test_a_sentence_still_resolves() -> None:
    assert day("do you have a consultation tomorrow evening") == dt.date(2027, 1, 7)


def test_nothing_named_returns_none() -> None:
    assert day("do you have anything free") is None
    assert day("") is None


# ---------------------------------------------------------------------------
# Weekday names
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("friday", dt.date(2027, 1, 8)),
        ("on friday", dt.date(2027, 1, 8)),
        ("this friday", dt.date(2027, 1, 8)),
        ("fri", dt.date(2027, 1, 8)),
        ("jumma", dt.date(2027, 1, 8)),
        ("monday", dt.date(2027, 1, 11)),
        ("sunday", dt.date(2027, 1, 10)),
        ("itwar", dt.date(2027, 1, 10)),
        ("saturday", dt.date(2027, 1, 9)),
    ],
)
def test_weekday_names(said: str, expected: dt.date) -> None:
    assert day(said) == expected


def test_next_weekday_skips_to_the_following_one() -> None:
    """Read on a Wednesday, "next Monday" is the Monday five days away.

    The genuinely ambiguous reading — the Monday of the week after — is not
    guessed at here; the resolved date is read back before anything is booked.
    """
    assert day("next monday") == dt.date(2027, 1, 11)
    assert day("coming monday") == dt.date(2027, 1, 11)


def test_this_and_next_differ_only_on_the_day_itself() -> None:
    """Asked on a Wednesday about Wednesday: "this" is today, "next" is a week on."""
    assert day("wednesday") == TODAY
    assert day("this wednesday") == TODAY
    assert day("next wednesday") == dt.date(2027, 1, 13)


def test_a_weekday_with_next_week_is_still_that_weekday() -> None:
    """ "next week on friday" must not collapse to today + 7."""
    assert day("next week on friday") == dt.date(2027, 1, 15)


# ---------------------------------------------------------------------------
# Explicit dates
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("2027-01-20", dt.date(2027, 1, 20)),
        ("20/01/2027", dt.date(2027, 1, 20)),
        ("20-01-2027", dt.date(2027, 1, 20)),
        ("20 jan", dt.date(2027, 1, 20)),
        ("20th january", dt.date(2027, 1, 20)),
        ("jan 20", dt.date(2027, 1, 20)),
        ("january 20th", dt.date(2027, 1, 20)),
        ("the 20th", dt.date(2027, 1, 20)),
        ("on the 20th", dt.date(2027, 1, 20)),
    ],
)
def test_explicit_dates(said: str, expected: dt.date) -> None:
    assert day(said) == expected


def test_a_past_month_rolls_to_next_year() -> None:
    """ "5 January" asked on 6 January means next year, not last week."""
    assert day("5 january") == dt.date(2028, 1, 5)
    assert day("3 jan") == dt.date(2028, 1, 3)


def test_a_past_day_of_month_rolls_to_next_month() -> None:
    assert day("the 3rd") == dt.date(2027, 2, 3)


def test_todays_date_resolves_to_today() -> None:
    assert day("the 6th") == TODAY


def test_an_impossible_date_is_rejected_rather_than_guessed() -> None:
    assert day("31 february") is None
    assert day("2027-02-31") is None


# ---------------------------------------------------------------------------
# Parts of the day
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "part"),
    [
        ("morning", "morning"),
        ("subah", "morning"),
        ("afternoon", "afternoon"),
        ("dopahar", "afternoon"),
        ("evening", "evening"),
        ("shaam", "evening"),
        ("tonight", "evening"),
        ("raat", "night"),
    ],
)
def test_day_parts(said: str, part: str) -> None:
    start, time_range, assumed = parse_time_of_day(said)
    assert start is None
    assert time_range == DAY_PARTS[part]
    assert assumed is False


def test_tonight_means_this_evening_not_late_night() -> None:
    """A clinic shut at 19:00 would offer nothing for a 19:00-23:00 window."""
    _, time_range, _ = parse_time_of_day("tonight")
    assert time_range == DAY_PARTS["evening"]


# ---------------------------------------------------------------------------
# Clock times
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("5 pm", dt.time(17, 0)),
        ("5pm", dt.time(17, 0)),
        ("5:30 pm", dt.time(17, 30)),
        ("5.30pm", dt.time(17, 30)),
        ("17:00", dt.time(17, 0)),
        ("9 am", dt.time(9, 0)),
        ("9:15 am", dt.time(9, 15)),
        ("12 pm", dt.time(12, 0)),
        ("12 am", dt.time(0, 0)),
        ("half past five", dt.time(17, 30)),
        ("half past 10 am", dt.time(10, 30)),
        ("five thirty pm", dt.time(17, 30)),
        ("5 o clock", dt.time(17, 0)),
        ("5 baje", dt.time(17, 0)),
    ],
)
def test_clock_times(said: str, expected: dt.time) -> None:
    start, _, _ = parse_time_of_day(said)
    assert start == expected


def test_a_bare_afternoon_hour_is_assumed_pm_and_flagged() -> None:
    start, _, assumed = parse_time_of_day("at 5")
    assert start == dt.time(17, 0)
    assert assumed is True, "the guess must be reported so the read-back spells it out"


def test_a_bare_morning_hour_stays_morning() -> None:
    start, _, assumed = parse_time_of_day("at 9")
    assert start == dt.time(9, 0)
    assert assumed is False


def test_the_24_hour_clock_is_never_a_guess() -> None:
    start, _, assumed = parse_time_of_day("18:00")
    assert start == dt.time(18, 0)
    assert assumed is False


def test_an_explicit_meridiem_is_never_a_guess() -> None:
    for said in ("5 pm", "5 am"):
        _, _, assumed = parse_time_of_day(said)
        assert assumed is False


def test_a_duration_is_not_read_as_a_time() -> None:
    """ "20 minutes" must not become 20:00."""
    start, time_range, _ = parse_time_of_day("it takes 20 minutes")
    assert start is None
    assert time_range is None


def test_a_phone_number_is_not_read_as_a_time() -> None:
    start, _, _ = parse_time_of_day("my number is 0300 0000001")
    assert start is None


def test_an_impossible_clock_time_is_rejected() -> None:
    assert parse_time_of_day("at 99")[0] is None
    assert parse_time_of_day("25:00")[0] is None


# ---------------------------------------------------------------------------
# Day and time together
# ---------------------------------------------------------------------------


def test_the_brief_example_next_monday_evening() -> None:
    parsed = when("next monday evening")
    assert parsed.day == dt.date(2027, 1, 11)
    assert parsed.time_range == DAY_PARTS["evening"]
    assert parsed.start is None


def test_the_brief_example_a_slot_tomorrow_at_5_pm() -> None:
    parsed = when("do you have a slot tomorrow at 5 pm")
    assert parsed.day == dt.date(2027, 1, 7)
    assert parsed.start == dt.time(17, 0)
    assert parsed.time_range is None


def test_an_exact_time_wins_over_a_day_part() -> None:
    """ "Tomorrow evening at six" is 18:00, not the whole evening."""
    parsed = when("tomorrow evening at six")
    assert parsed.day == dt.date(2027, 1, 7)
    assert parsed.start == dt.time(18, 0)
    assert parsed.time_range is None


def test_a_time_with_no_day_leaves_the_day_open() -> None:
    parsed = when("anything at 5 pm")
    assert parsed.day is None
    assert parsed.start == dt.time(17, 0)
    assert not parsed.is_empty


def test_an_empty_phrase_is_empty() -> None:
    assert when("hello there").is_empty
    assert when("").is_empty


def test_the_caller_words_are_kept_for_the_audit_log() -> None:
    assert when("  next monday evening  ").said == "next monday evening"


def test_now_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError, match="aware"):
        parse_day("tomorrow", now=dt.datetime(2027, 1, 6, 10, 0), tz=KARACHI)


# ---------------------------------------------------------------------------
# Karachi, not UTC
# ---------------------------------------------------------------------------


def test_tomorrow_follows_the_karachi_day_not_the_utc_one() -> None:
    """At 02:00 Karachi on the 7th it is still 21:00 UTC on the 6th.

    A parser working off the UTC date would answer "the 7th" for tomorrow,
    when the caller means the 8th.
    """
    late = karachi(2027, 1, 7, 2, 0)
    assert late.astimezone(dt.UTC).date() == dt.date(2027, 1, 6)
    assert parse_day("today", now=late, tz=KARACHI) == dt.date(2027, 1, 7)
    assert parse_day("tomorrow", now=late, tz=KARACHI) == dt.date(2027, 1, 8)


def test_the_weekday_is_the_karachi_weekday() -> None:
    """23:30 UTC Thursday is 04:30 Friday in Karachi, so "friday" is today."""
    moment = dt.datetime(2027, 1, 7, 23, 30, tzinfo=dt.UTC)
    assert moment.weekday() == 3  # Thursday, in UTC
    assert parse_day("friday", now=moment, tz=KARACHI) == dt.date(2027, 1, 8)
    assert parse_day("today", now=moment, tz=KARACHI) == dt.date(2027, 1, 8)


# ---------------------------------------------------------------------------
# Which number in the sentence is the hour
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "7 January at 6 pm",
        "January 7 at 6pm",
        "the 7th of January at 6 pm",
        "7 jan at 6 pm",
    ],
)
def test_a_day_number_is_not_mistaken_for_the_hour(said) -> None:
    """An explicit am or pm wins over whichever number came first.

    Found by driving the live server: "7 January at 6 pm" booked 7 pm. The
    earliest number in the sentence was taken as the hour, and the word "at"
    appearing later in the string was read as if it introduced it — so the day
    number became the time and the caller's actual "6 pm" was discarded. An
    hour wrong is worse than not understood, because nothing looks broken.
    """
    parsed = when(said)
    assert parsed.day == dt.date(2027, 1, 7)
    assert parsed.start == dt.time(18, 0)
    assert parsed.ampm_assumed is False


def test_a_month_after_a_number_is_a_date_not_an_hour() -> None:
    parsed = when("7 January")
    assert parsed.day == dt.date(2027, 1, 7)
    assert parsed.start is None, "no time was said, so none should be invented"


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("at 5", dt.time(17, 0)),
        ("5 o clock", dt.time(17, 0)),
        ("5 baje", dt.time(17, 0)),
        ("at six", dt.time(18, 0)),
        ("tomorrow evening at six", dt.time(18, 0)),
    ],
)
def test_a_bare_hour_is_still_understood(said, expected) -> None:
    """Reordering the branches must not cost the am/pm-free phrasings."""
    assert when(said).start == expected
