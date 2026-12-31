"""Turning what a caller said into a date and a time, in Asia/Karachi.

Date arithmetic is done here, in Python, and not by the language model —
models are unreliable at "what date is next Monday" and a wrong answer here
books the wrong day. The model's job is to pass the caller's words through;
this module resolves them against an injected `now`, which is what makes every
rule below testable to the minute.

Two ambiguities cannot be resolved by any parser, and are handled by being
*reported* rather than guessed at:

* **"next Monday"** read on a Wednesday might mean the Monday four days away
  or the one eleven days away. The rule here is documented below and the
  resolved date is always read back to the caller before anything is booked.
* **A bare hour** ("book me at five") has no am/pm. The rule below guesses,
  sets `ampm_assumed`, and the caller is expected to say the hour in full when
  reading the appointment back.

Confirm-before-act is what makes those guesses safe, not the guessing itself.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo

__all__ = [
    "DAY_PARTS",
    "ParsedWhen",
    "parse_day",
    "parse_time_of_day",
    "parse_when",
]

# Vague parts of the day, as local wall-clock windows. These are intersected
# with real opening hours downstream by `free_slots`, so a clinic shut at 21:00
# will never offer a 20:30 "evening" slot just because this table allows it.
DAY_PARTS: dict[str, tuple[dt.time, dt.time]] = {
    "morning": (dt.time(9), dt.time(12)),
    "afternoon": (dt.time(12), dt.time(17)),
    "evening": (dt.time(17), dt.time(21)),
    "night": (dt.time(19), dt.time(23)),
}

# Urdu, as a caller is likely to say it in a Karachi clinic. Romanised,
# because that is what browser speech recognition returns for mixed speech.
_DAY_PART_WORDS: dict[str, str] = {
    "morning": "morning",
    "subah": "morning",
    "savera": "morning",
    "afternoon": "afternoon",
    "midday": "afternoon",
    "noon": "afternoon",
    "dopahar": "afternoon",
    "evening": "evening",
    "shaam": "evening",
    "sham": "evening",
    "night": "night",
    # "tonight" is when someone wants to be seen *this evening*, not at 22:00:
    # mapping it to `night` would offer nothing at a clinic that shuts at 19:00.
    "tonight": "evening",
    "raat": "night",
}

_WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "peer": 0,
    "somwar": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "mangal": 1,
    "wednesday": 2,
    "wed": 2,
    "budh": 2,
    "thursday": 3,
    "thu": 3,
    "thurs": 3,
    "jumerat": 3,
    "jumeraat": 3,
    "friday": 4,
    "fri": 4,
    "jumma": 4,
    "juma": 4,
    "saturday": 5,
    "sat": 5,
    "hafta": 5,
    "sanichar": 5,
    "sunday": 6,
    "sun": 6,
    "itwar": 6,
    "aitwar": 6,
}

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_NUMBER_WORDS: dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}

# A bare hour with no am/pm. Clinics and salons open in the morning and close
# in the evening, so an afternoon reading is right far more often: "five"
# means 17:00, "nine" means 09:00. `ampm_assumed` records that this fired.
_ASSUME_PM_FROM = 1
_ASSUME_PM_UNTIL = 7


@dataclass(frozen=True, slots=True)
class ParsedWhen:
    """What could be extracted from a caller's phrasing.

    Attributes:
        day: the resolved local calendar day, if one was named.
        start: an exact local start time, if one was named.
        time_range: a vaguer local window ("evening"), if one was named.
        ampm_assumed: `start` came from a bare hour and am/pm was guessed.
        said: the text this came from, kept for the audit log.
    """

    day: dt.date | None = None
    start: dt.time | None = None
    time_range: tuple[dt.time, dt.time] | None = None
    ampm_assumed: bool = False
    said: str = ""

    @property
    def is_empty(self) -> bool:
        return self.day is None and self.start is None and self.time_range is None


def _normalise(text: str) -> str:
    """Lowercase, drop punctuation that never carries meaning, collapse space."""
    lowered = text.casefold()
    # "5.30" is a time, not a sentence boundary: normalise it to "5:30" before
    # the full stop is stripped, or the minutes are lost.
    lowered = re.sub(r"(?<=\d)\.(?=\d)", ":", lowered)
    # Keep : / - and digits; they appear in 17:00, 5/1 and 2027-01-05.
    cleaned = re.sub(r"[^\w:/\-]+", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


# ---------------------------------------------------------------------------
# Days
# ---------------------------------------------------------------------------


def parse_day(text: str, *, now: dt.datetime, tz: ZoneInfo) -> dt.date | None:
    """Resolve the day a caller named, against `now` in `tz`.

    Recognises, in order of specificity: an ISO date; a day and month in
    either order; a bare day of the month; relative words (today, tomorrow,
    the day after, yesterday, next week); and weekday names.

    Weekday rules, which differ only when today *is* that weekday:

    * ``monday`` / ``this monday`` -> the soonest Monday, today included.
    * ``next monday`` -> the soonest Monday strictly after today.

    Returns None when no day was named, which the caller should read as "the
    question was about a time today", not as an error.
    """
    if now.tzinfo is None:
        raise ValueError("parse_day() needs an aware `now`")
    said = _normalise(text)
    if not said:
        return None
    today = now.astimezone(tz).date()

    # 2027-01-05, and 05-01-2027 / 05/01/2027 (day first, as written locally)
    iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", said)
    if iso:
        return _safe_date(int(iso[1]), int(iso[2]), int(iso[3]))
    dmy = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", said)
    if dmy:
        return _safe_date(int(dmy[3]), int(dmy[2]), int(dmy[1]))

    month_names = "|".join(_MONTHS)
    # "5 jan", "5th january"
    day_month = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? ({month_names})\b", said)
    if day_month:
        return _forward_from(today, _MONTHS[day_month[2]], int(day_month[1]))
    # "jan 5", "january 5th"
    month_day = re.search(rf"\b({month_names}) (\d{{1,2}})(?:st|nd|rd|th)?\b", said)
    if month_day:
        return _forward_from(today, _MONTHS[month_day[1]], int(month_day[2]))

    # "on the 5th", "the 23rd"
    ordinal = re.search(r"\bthe (\d{1,2})(?:st|nd|rd|th)\b", said)
    if ordinal:
        return _next_day_of_month(today, int(ordinal[1]))
    bare_ordinal = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", said)
    if bare_ordinal:
        return _next_day_of_month(today, int(bare_ordinal[1]))

    # Relative words. "day after tomorrow" is checked before "tomorrow" so the
    # longer phrase wins.
    if re.search(r"\b(day after tomorrow|parso|parson)\b", said):
        return today + dt.timedelta(days=2)
    if re.search(r"\b(tomorrow|tomorow|tmrw|kal)\b", said):
        # "kal" is both yesterday and tomorrow in Urdu. A caller ringing to
        # make an appointment is looking forward, so it resolves to tomorrow;
        # the read-back names the date either way.
        return today + dt.timedelta(days=1)
    if re.search(r"\b(yesterday)\b", said):
        return today - dt.timedelta(days=1)
    if re.search(r"\b(today|tonight|aaj)\b", said):
        return today
    next_week = bool(re.search(r"\bnext week\b", said))
    weekday = _weekday_in(said)

    if next_week and weekday is None:
        return today + dt.timedelta(days=7)

    if weekday is not None:
        if next_week:
            # "next week on friday" is the Friday of the following week, so the
            # search starts seven days out rather than from today.
            return _weekday_on_or_after(today + dt.timedelta(days=7), weekday, strictly_after=False)
        wants_next = bool(re.search(r"\b(next|coming|agle|agla)\b", said))
        return _weekday_on_or_after(today, weekday, strictly_after=wants_next)

    return None


def _weekday_in(said: str) -> int | None:
    for word, number in _WEEKDAYS.items():
        if re.search(rf"\b{word}\b", said):
            return number
    return None


def _weekday_on_or_after(today: dt.date, weekday: int, *, strictly_after: bool) -> dt.date:
    delta = (weekday - today.weekday()) % 7
    if delta == 0 and strictly_after:
        delta = 7
    return today + dt.timedelta(days=delta)


def _safe_date(year: int, month: int, day: int) -> dt.date | None:
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None  # "the 31st" of a 30-day month, and similar


def _forward_from(today: dt.date, month: int, day: int) -> dt.date | None:
    """A month and day with no year: this year, or next if already past."""
    candidate = _safe_date(today.year, month, day)
    if candidate is None:
        return None
    if candidate < today:
        return _safe_date(today.year + 1, month, day)
    return candidate


def _next_day_of_month(today: dt.date, day: int) -> dt.date | None:
    """A bare day of the month: this month, or next if already past."""
    if not 1 <= day <= 31:
        return None
    candidate = _safe_date(today.year, today.month, day)
    if candidate is not None and candidate >= today:
        return candidate
    month = today.month + 1
    year = today.year + (month > 12)
    month = month - 12 if month > 12 else month
    return _safe_date(year, month, day)


# ---------------------------------------------------------------------------
# Times
# ---------------------------------------------------------------------------


def parse_time_of_day(
    text: str,
) -> tuple[dt.time | None, tuple[dt.time, dt.time] | None, bool]:
    """Extract an exact time, or a vaguer window, from a caller's phrasing.

    Returns `(start, time_range, ampm_assumed)`. An exact time wins over a day
    part, so "tomorrow evening at six" resolves to 18:00 rather than the whole
    evening.
    """
    said = _normalise(text)
    if not said:
        return None, None, False

    exact, assumed = _parse_exact_time(said)
    if exact is not None:
        return exact, None, assumed

    for word, part in _DAY_PART_WORDS.items():
        if re.search(rf"\b{word}\b", said):
            return None, DAY_PARTS[part], False

    return None, None, False


def _parse_exact_time(said: str) -> tuple[dt.time | None, bool]:
    numbers = "|".join(_NUMBER_WORDS)

    # 17:00, 5:30 pm, 5.30pm is normalised to "5 30pm" so is not matched here.
    match = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", said)
    if match:
        return _build_time(int(match[1]), int(match[2]), match[3])

    # "half past five", "half past 5"
    match = re.search(rf"\bhalf past (\d{{1,2}}|{numbers})\b", said)
    if match:
        return _build_time(_to_number(match[1]), 30, _meridiem_in(said))

    # "five thirty", "5 30" — a spoken half hour without a colon.
    match = re.search(rf"\b(\d{{1,2}}|{numbers})[\s-]+(thirty|30)\b", said)
    if match:
        return _build_time(_to_number(match[1]), 30, _meridiem_in(said))

    # From here the hour is a bare number, so which number is picked matters.
    # An explicit am or pm is checked first, before anything else: in
    # "7 january at 6 pm" the day number comes first in the sentence, and
    # taking the earliest number booked the caller an hour late — the word
    # "at" was found later in the string and read as if it introduced the 7.
    match = re.search(rf"\b(\d{{1,2}}|{numbers})\s*(am|pm)\b", said)
    if match:
        return _build_time(_to_number(match[1]), 0, match[2])

    # "at 5" — the number the caller actually introduced as a time. A number
    # followed by a month is part of a date ("at 7 january"), never the hour.
    months = "|".join(_MONTHS)
    match = re.search(
        rf"\bat\s+(\d{{1,2}}|{numbers})\b(?!\s*(?:{months})\b)",
        said,
    )
    if match:
        return _build_time(_to_number(match[1]), 0, None)

    # "5 o clock", "5 baje"
    match = re.search(
        rf"\b(\d{{1,2}}|{numbers})\s*(?:o\s*clock|oclock|baje|bajay)\b",
        said,
    )
    if match:
        return _build_time(_to_number(match[1]), 0, _meridiem_in(said))

    return None, False


def _meridiem_in(said: str) -> str | None:
    match = re.search(r"\b(am|pm)\b", said)
    return match[1] if match else None


def _to_number(token: str) -> int:
    return _NUMBER_WORDS.get(token, 0) if not token.isdigit() else int(token)


def _build_time(hour: int, minute: int, meridiem: str | None) -> tuple[dt.time | None, bool]:
    if not 0 <= minute <= 59:
        return None, False

    if meridiem == "pm":
        if not 1 <= hour <= 12:
            return (dt.time(hour, minute), False) if 13 <= hour <= 23 else (None, False)
        hour = hour if hour == 12 else hour + 12
        return dt.time(hour, minute), False
    if meridiem == "am":
        if not 1 <= hour <= 12:
            return None, False
        hour = 0 if hour == 12 else hour
        return dt.time(hour, minute), False

    # No am/pm was said.
    if 13 <= hour <= 23:
        return dt.time(hour, minute), False  # 24-hour clock, unambiguous
    if not 0 <= hour <= 12:
        return None, False
    if _ASSUME_PM_FROM <= hour <= _ASSUME_PM_UNTIL:
        return dt.time(hour + 12, minute), True
    return dt.time(hour, minute), False


# ---------------------------------------------------------------------------
# Both together
# ---------------------------------------------------------------------------


def parse_when(text: str, *, now: dt.datetime, tz: ZoneInfo) -> ParsedWhen:
    """Resolve a whole phrase: "next monday evening", "tomorrow at 5 pm"."""
    start, time_range, assumed = parse_time_of_day(text)
    return ParsedWhen(
        day=parse_day(text, now=now, tz=tz),
        start=start,
        time_range=time_range,
        ampm_assumed=assumed,
        said=text.strip(),
    )
