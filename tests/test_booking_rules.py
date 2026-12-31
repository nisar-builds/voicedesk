"""The rules, enforced in Python rather than asked for in a prompt.

Every test here stands in for a language model that got it wrong: invented a
time, ignored the prayer break, mis-heard a date, or skipped straight to
booking without checking. None of them may produce an appointment.

Fixed at Wednesday 6 January 2027, 10:00 Karachi:

    Mon 4 | Tue 5 | **Wed 6** | Thu 7 | Fri 8 | Sat 9 | Sun 10 | Mon 11
"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from app.db.models import Booking
from app.tools import ResultCode, book_appointment, cancel_appointment, reschedule_appointment
from tests.factories import karachi

ALI = {"customer_name": "Ali Raza", "phone": "0300 0000001"}
FATIMA = {"customer_name": "Fatima Sheikh", "phone": "0300 0000002"}


async def book(ctx, start: dt.datetime, service: str = "Consultation", **extra):
    return await book_appointment(
        ctx, **{**ALI, "service": service, "start": start.isoformat(), **extra}
    )


async def live_bookings(ctx) -> list[Booking]:
    return list(await ctx.session.scalars(select(Booking).where(Booking.status == "booked")))


# ---------------------------------------------------------------------------
# Nothing in the past
# ---------------------------------------------------------------------------


async def test_a_time_earlier_today_is_refused(ctx) -> None:
    result = await book(ctx, karachi(2027, 1, 6, 9, 0))
    assert result.code is ResultCode.IN_THE_PAST
    assert "already passed" in result.message
    assert await live_bookings(ctx) == []


async def test_a_day_last_week_is_refused(ctx) -> None:
    result = await book(ctx, karachi(2027, 1, 4, 11, 0))
    assert result.code is ResultCode.IN_THE_PAST
    assert await live_bookings(ctx) == []


async def test_a_time_inside_the_lead_window_is_refused(ctx) -> None:
    """10:05 is in the future but inside the 15-minute notice period."""
    result = await book(ctx, karachi(2027, 1, 6, 10, 5))
    assert result.code is ResultCode.IN_THE_PAST
    assert "notice" in result.message


async def test_a_time_just_past_the_lead_window_is_accepted(ctx) -> None:
    result = await book(ctx, karachi(2027, 1, 6, 10, 15))
    assert result.ok, result.message


async def test_rescheduling_into_the_past_is_refused(ctx) -> None:
    booked = await book(ctx, karachi(2027, 1, 7, 17, 0))
    moved = await reschedule_appointment(
        ctx,
        booking_id=booked.data["booking_id"],
        new_start=karachi(2027, 1, 5, 11, 0).isoformat(),
    )
    assert moved.code is ResultCode.IN_THE_PAST

    still = await live_bookings(ctx)
    assert len(still) == 1
    assert still[0].starts_at == karachi(2027, 1, 7, 17, 0), "the original must survive"


# ---------------------------------------------------------------------------
# Nothing outside opening hours
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "why"),
    [
        (karachi(2027, 1, 7, 8, 0), "before opening"),
        (karachi(2027, 1, 7, 19, 0), "at closing time"),
        (karachi(2027, 1, 7, 22, 0), "late at night"),
        (karachi(2027, 1, 7, 3, 0), "the small hours"),
    ],
)
async def test_outside_the_working_day_is_refused(ctx, start, why) -> None:
    result = await book(ctx, start)
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS, why
    assert await live_bookings(ctx) == []


async def test_an_appointment_that_would_overrun_closing_is_refused(ctx) -> None:
    """18:50 + 20 minutes ends at 19:10; the clinic shuts at 19:00."""
    result = await book(ctx, karachi(2027, 1, 7, 18, 50))
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS
    assert await live_bookings(ctx) == []


async def test_an_appointment_that_ends_exactly_at_closing_is_allowed(ctx) -> None:
    result = await book(ctx, karachi(2027, 1, 7, 18, 40))
    assert result.ok, result.message


async def test_sunday_is_refused_and_says_why(ctx) -> None:
    result = await book(ctx, karachi(2027, 1, 10, 11, 0))
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS
    assert "closed on Sundays" in result.message


async def test_a_public_holiday_is_refused_and_says_why(ctx) -> None:
    result = await book(ctx, karachi(2027, 3, 23, 11, 0))
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS
    assert "public holiday" in result.message


async def test_saturdays_shorter_hours_are_respected(ctx) -> None:
    """Saturday is 10:00-16:00, not the weekday 09:00-19:00."""
    assert (await book(ctx, karachi(2027, 1, 9, 9, 0))).code is (ResultCode.OUTSIDE_OPENING_HOURS)
    assert (await book(ctx, karachi(2027, 1, 9, 16, 0))).code is (ResultCode.OUTSIDE_OPENING_HOURS)
    assert (await book(ctx, karachi(2027, 1, 9, 15, 30))).ok


# ---------------------------------------------------------------------------
# The Friday prayer break
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "why"),
    [
        (karachi(2027, 1, 8, 13, 0), "squarely inside the break"),
        (karachi(2027, 1, 8, 12, 40), "starts before, runs into it"),
        (karachi(2027, 1, 8, 14, 0), "starts inside, runs past the end"),
        (karachi(2027, 1, 8, 12, 45), "exactly as it begins"),
    ],
)
async def test_the_prayer_break_is_refused(ctx, start, why) -> None:
    result = await book(ctx, start)
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS, why
    assert await live_bookings(ctx) == []


async def test_the_refusal_names_the_prayer_break(ctx) -> None:
    """A caller should learn why, not just that they cannot."""
    result = await book(ctx, karachi(2027, 1, 8, 13, 0))
    assert "Jummah prayer" in result.message
    assert "12:45" in result.message


@pytest.mark.parametrize(
    "start",
    [karachi(2027, 1, 8, 12, 15), karachi(2027, 1, 8, 14, 15)],
)
async def test_either_side_of_the_prayer_break_is_allowed(ctx, start) -> None:
    result = await book(ctx, start)
    assert result.ok, result.message


async def test_the_break_does_not_block_other_weekdays(ctx) -> None:
    """13:00 on a Thursday is an ordinary working hour."""
    assert (await book(ctx, karachi(2027, 1, 7, 13, 0))).ok


async def test_a_longer_service_needs_the_whole_gap_before_the_break(ctx) -> None:
    """A 40-minute health check cannot start at 12:15 on a Friday."""
    result = await book(ctx, karachi(2027, 1, 8, 12, 15), service="Health check")
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS
    assert (await book(ctx, karachi(2027, 1, 8, 12, 0), service="Health check")).ok


# ---------------------------------------------------------------------------
# No double booking
# ---------------------------------------------------------------------------


async def test_the_same_practitioner_cannot_be_booked_twice(ctx) -> None:
    first = await book(ctx, karachi(2027, 1, 7, 17, 0), practitioner="Dr. Bilal")
    assert first.ok
    second = await book_appointment(
        ctx,
        **FATIMA,
        service="Consultation",
        start=karachi(2027, 1, 7, 17, 0).isoformat(),
        practitioner="Dr. Bilal",
    )
    assert second.code is ResultCode.SLOT_TAKEN
    assert len(await live_bookings(ctx)) == 1


async def test_an_overlapping_time_is_refused_not_just_an_identical_one(ctx) -> None:
    """17:00-17:20 is taken, so 17:10 clashes even though it is a different time."""
    await book(ctx, karachi(2027, 1, 7, 17, 0), practitioner="Dr. Bilal")
    clash = await book_appointment(
        ctx,
        **FATIMA,
        service="Consultation",
        start=karachi(2027, 1, 7, 17, 10).isoformat(),
        practitioner="Dr. Bilal",
    )
    assert clash.code is ResultCode.SLOT_TAKEN


async def test_back_to_back_appointments_are_allowed(ctx) -> None:
    """The slot engine offers these, so the write path must accept them."""
    await book(ctx, karachi(2027, 1, 7, 17, 0), practitioner="Dr. Bilal")
    next_up = await book_appointment(
        ctx,
        **FATIMA,
        service="Consultation",
        start=karachi(2027, 1, 7, 17, 20).isoformat(),
        practitioner="Dr. Bilal",
    )
    assert next_up.ok, next_up.message
    assert len(await live_bookings(ctx)) == 2


async def test_a_busy_practitioner_falls_through_to_a_colleague(ctx) -> None:
    """With nobody named, a taken time is filled by whoever is free."""
    first = await book(ctx, karachi(2027, 1, 7, 17, 0))
    second = await book_appointment(
        ctx, **FATIMA, service="Consultation", start=karachi(2027, 1, 7, 17, 0).isoformat()
    )
    assert second.ok, second.message
    assert second.data["practitioner"] != first.data["practitioner"]


async def test_when_everyone_is_busy_the_slot_is_refused_with_alternatives(ctx) -> None:
    from app.db.models import Practitioner

    people = list(await ctx.session.scalars(select(Practitioner)))
    clinic_staff = [p for p in people if p.business_id == ctx.business.id]
    for person in clinic_staff:
        result = await book_appointment(
            ctx,
            **FATIMA,
            service="Consultation",
            start=karachi(2027, 1, 7, 17, 0).isoformat(),
            practitioner=person.name,
        )
        assert result.ok, result.message

    full = await book(ctx, karachi(2027, 1, 7, 17, 0))
    assert full.code is ResultCode.SLOT_TAKEN
    assert full.data["alternatives"], "a refusal should offer the nearest times"
    assert "just been taken" in full.message


async def test_a_cancelled_appointment_does_not_block_the_slot(ctx) -> None:
    booked = await book(ctx, karachi(2027, 1, 7, 17, 0), practitioner="Dr. Bilal")
    await cancel_appointment(ctx, booking_id=booked.data["booking_id"])

    again = await book_appointment(
        ctx,
        **FATIMA,
        service="Consultation",
        start=karachi(2027, 1, 7, 17, 0).isoformat(),
        practitioner="Dr. Bilal",
    )
    assert again.ok, again.message


async def test_rescheduling_onto_a_taken_slot_leaves_the_original_alone(ctx) -> None:
    """A failed move must not lose the appointment it was moving."""
    mine = await book(ctx, karachi(2027, 1, 7, 17, 0), practitioner="Dr. Bilal")
    from app.db.models import Practitioner

    clinic_staff = [
        p
        for p in await ctx.session.scalars(select(Practitioner))
        if p.business_id == ctx.business.id
    ]
    for person in clinic_staff:
        await book_appointment(
            ctx,
            **FATIMA,
            service="Consultation",
            start=karachi(2027, 1, 7, 18, 0).isoformat(),
            practitioner=person.name,
        )

    moved = await reschedule_appointment(
        ctx,
        booking_id=mine.data["booking_id"],
        new_start=karachi(2027, 1, 7, 18, 0).isoformat(),
    )
    assert moved.code is ResultCode.SLOT_TAKEN

    survivors = await live_bookings(ctx)
    mine_again = [b for b in survivors if b.id == mine.data["booking_id"]]
    assert len(mine_again) == 1
    assert mine_again[0].starts_at == karachi(2027, 1, 7, 17, 0)
    assert mine_again[0].status == "booked"


# ---------------------------------------------------------------------------
# A rule holds however the model phrases the request
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start",
    [
        "friday at 1 pm",
        "2027-01-08T13:00:00+05:00",
        "2027-01-08T13:00:00",
        "friday 13:00",
    ],
)
async def test_the_prayer_break_holds_whatever_format_the_time_arrives_in(ctx, start: str) -> None:
    result = await book_appointment(ctx, **ALI, service="Consultation", start=start)
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS, start
    assert await live_bookings(ctx) == []


async def test_a_model_that_skips_checking_still_cannot_book_a_closed_day(ctx) -> None:
    """book_appointment is never a thin wrapper over the model's judgement."""
    result = await book_appointment(ctx, **ALI, service="Consultation", start="sunday at 11 am")
    assert not result.ok
    assert await live_bookings(ctx) == []


async def test_the_salon_has_its_own_closed_day(salon_ctx) -> None:
    """Monday is the salon's day off, and a Monday at the clinic is fine."""
    result = await book_appointment(
        salon_ctx,
        **ALI,
        service="Haircut",
        start=karachi(2027, 1, 11, 12, 0).isoformat(),
    )
    assert result.code is ResultCode.OUTSIDE_OPENING_HOURS
    assert "closed on Mondays" in result.message


# ---------------------------------------------------------------------------
# Against real PostgreSQL
#
# SQLite serialises writers, so it cannot show two callers racing for the same
# slot. These run only with `-m postgres` against a live database, where the
# `EXCLUDE USING gist` constraint is the backstop behind the row lock.
# ---------------------------------------------------------------------------


@pytest.mark.postgres
async def test_two_callers_racing_for_one_slot_produce_one_booking(pg_ctx) -> None:
    """Two genuine connections, one slot, one booking.

    In practice the row lock is what resolves this: the second caller waits on
    `SELECT ... FOR UPDATE` until the first commits, then re-checks and finds
    the slot gone. The exclusion constraint sits behind that as the backstop —
    `tests/test_double_booking.py` is where it is tested directly, by inserting
    overlapping rows without going through the tool at all.
    """
    import asyncio

    build, maker = pg_ctx
    start = karachi(2027, 1, 7, 17, 0).isoformat()

    async def attempt(name: str, phone: str):
        async with maker() as session:
            ctx = await build(session)
            return await book_appointment(
                ctx,
                customer_name=name,
                phone=phone,
                service="Consultation",
                start=start,
                practitioner="Dr. Bilal",
            )

    results = await asyncio.gather(
        attempt("Ali Raza", "0300 0000001"),
        attempt("Fatima Sheikh", "0300 0000002"),
        return_exceptions=True,
    )
    for result in results:
        assert not isinstance(result, Exception), result

    won = [r for r in results if r.ok]
    lost = [r for r in results if not r.ok]
    assert len(won) == 1, [r.message for r in results]
    assert lost[0].code is ResultCode.SLOT_TAKEN

    async with maker() as check:
        live = list(
            await check.scalars(
                select(Booking)
                .where(Booking.status == "booked")
                .where(Booking.practitioner_id == won[0].data["practitioner_id"])
            )
        )
    assert len(live) == 1


@pytest.mark.postgres
async def test_the_rules_hold_on_postgres_too(pg_ctx) -> None:
    """The same refusals, against the real column types and constraints.

    The timestamps are `timestamptz` here and naive-but-UTC in SQLite, so the
    Friday break and the closing time are worth re-checking on the real thing.
    """
    build, maker = pg_ctx
    async with maker() as session:
        ctx = await build(session)
        assert (await book(ctx, karachi(2027, 1, 8, 13, 0))).code is (
            ResultCode.OUTSIDE_OPENING_HOURS
        )
        assert (await book(ctx, karachi(2027, 1, 7, 18, 50))).code is (
            ResultCode.OUTSIDE_OPENING_HOURS
        )
        assert (await book(ctx, karachi(2027, 1, 6, 9, 0))).code is ResultCode.IN_THE_PAST
        assert (await book(ctx, karachi(2027, 1, 7, 17, 0))).ok


@pytest.mark.postgres
async def test_a_booking_round_trips_through_postgres_in_karachi_time(pg_ctx) -> None:
    build, maker = pg_ctx
    async with maker() as session:
        ctx = await build(session)
        result = await book(ctx, karachi(2027, 1, 7, 17, 0))
        assert result.ok, result.message
        assert result.data["when"] == "Thu 07 Jan, 5:00 pm"

    async with maker() as check:
        stored = await check.scalar(select(Booking).where(Booking.status == "booked"))
        assert stored.starts_at == karachi(2027, 1, 7, 17, 0)
        # Read back as UTC: 17:00 in Karachi is 12:00 UTC, with no DST to muddy it.
        assert stored.starts_at.hour == 12


async def test_a_closed_time_says_what_the_hours_are(ctx) -> None:
    """A caller who hears "outside our opening hours" has to guess again."""
    result = await book(ctx, karachi(2027, 1, 7, 22, 0))
    assert "09:00 to 19:00" in result.message

    saturday = await book(ctx, karachi(2027, 1, 9, 9, 0))
    assert "10:00 to 16:00" in saturday.message


async def test_an_overrun_says_so_rather_than_quoting_the_hours(ctx) -> None:
    result = await book(ctx, karachi(2027, 1, 7, 18, 50))
    assert "past closing" in result.message
    assert "19:00" in result.message


async def test_a_named_doctor_being_busy_offers_a_colleague_at_the_same_time(ctx) -> None:
    """The most useful thing to say, and it stops the refusal offering 5pm for 5pm."""
    await book(ctx, karachi(2027, 1, 7, 17, 0), practitioner="Dr. Bilal")
    clash = await book_appointment(
        ctx,
        **FATIMA,
        service="Consultation",
        start=karachi(2027, 1, 7, 17, 0).isoformat(),
        practitioner="Dr. Bilal",
    )
    assert clash.code is ResultCode.SLOT_TAKEN
    assert "Dr. Bilal Ahmed is booked at Thu 07 Jan, 5:00 pm" in clash.message
    assert "is free then" in clash.message
    assert clash.data["alternatives"][0]["starts_at"] == karachi(2027, 1, 7, 17, 0)


async def test_a_refusal_never_offers_the_time_it_just_refused(ctx) -> None:
    """With nobody named, every alternative must be a different time."""
    from app.db.models import Practitioner

    clinic_staff = [
        p
        for p in await ctx.session.scalars(select(Practitioner))
        if p.business_id == ctx.business.id
    ]
    for person in clinic_staff:
        await book_appointment(
            ctx,
            **FATIMA,
            service="Consultation",
            start=karachi(2027, 1, 7, 17, 0).isoformat(),
            practitioner=person.name,
        )

    full = await book(ctx, karachi(2027, 1, 7, 17, 0))
    assert full.code is ResultCode.SLOT_TAKEN
    for alternative in full.data["alternatives"]:
        assert alternative["starts_at"] != karachi(2027, 1, 7, 17, 0)
