"""Converting between a business's local wall clock and UTC.

Opening hours are local facts ("we open at nine"). Bookings are instants
(UTC). Everything that crosses between the two goes through here, so there is
one place to look when a Karachi appointment shows up an hour out.

Asia/Karachi has had no DST since 2009, but nothing below assumes that: each
local time is resolved against the zone on that specific date.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

UTC = dt.UTC


def to_utc(day: dt.date, clock: dt.time, tz: ZoneInfo) -> dt.datetime:
    """Local wall-clock ``day`` at ``clock`` in ``tz``, as a UTC instant."""
    local = dt.datetime.combine(day, clock).replace(tzinfo=tz)
    return local.astimezone(UTC)


def to_local(moment: dt.datetime, tz: ZoneInfo) -> dt.datetime:
    """A UTC-aware instant as a ``tz``-aware local datetime."""
    if moment.tzinfo is None:
        raise ValueError("to_local() needs an aware datetime")
    return moment.astimezone(tz)


def local_date(moment: dt.datetime, tz: ZoneInfo) -> dt.date:
    """Which local calendar day an instant falls on."""
    return to_local(moment, tz).date()


def local_time(moment: dt.datetime, tz: ZoneInfo) -> dt.time:
    """The local wall-clock time of an instant."""
    return to_local(moment, tz).timetz().replace(tzinfo=None)


def format_local(moment: dt.datetime, tz: ZoneInfo) -> str:
    """A short spoken-friendly rendering: ``Tue 06 Jan, 5:00 pm``."""
    local = to_local(moment, tz)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{local:%a %d %b}, {hour}:{local:%M} {local:%p}".replace("AM", "am").replace("PM", "pm")
