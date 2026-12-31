"""The six tools, through their public interface.

Every test runs at a fixed instant — Wednesday 6 January 2027, 10:00 Karachi —
against a clinic whose diary has been emptied, so a result is caused by the
behaviour under test and never by the seed's pseudo-random appointments.

    Mon 4 | Tue 5 | **Wed 6** | Thu 7 | Fri 8 | Sat 9 | Sun 10 | Mon 11
"""

from __future__ import annotations

import datetime as dt
import json

from sqlalchemy import select

from app.db.models import Booking, CallbackRequest, Customer
from app.tools import (
    ResultCode,
    book_appointment,
    cancel_appointment,
    check_slots,
    create_callback_request,
    get_business_info,
    list_my_appointments,
    reschedule_appointment,
)
from tests.factories import KARACHI, karachi

ALI = {"customer_name": "Ali Raza", "phone": "0300 0000001"}
TOMORROW_5PM = karachi(2027, 1, 7, 17, 0)


async def _book(ctx, start=TOMORROW_5PM, service="Consultation", **extra):
    """Make one appointment and return its result."""
    return await book_appointment(
        ctx, **{**ALI, "service": service, "start": start.isoformat(), **extra}
    )


# ---------------------------------------------------------------------------
# check_slots
# ---------------------------------------------------------------------------


async def test_check_slots_offers_a_short_list(ctx) -> None:
    """Three times at most: a spoken list of twenty is unusable."""
    result = await check_slots(ctx, service="Consultation", date="tomorrow")
    assert result.ok
    assert len(result.data["slots"]) <= 3
    assert result.data["total_free"] > 3
    assert "free at" in result.message


async def test_check_slots_understands_tomorrow(ctx) -> None:
    result = await check_slots(ctx, service="Consultation", date="tomorrow")
    assert result.data["date"] == dt.date(2027, 1, 7)


async def test_check_slots_understands_next_monday_evening(ctx) -> None:
    """The brief's example, end to end."""
    result = await check_slots(
        ctx, service="Consultation", date="next monday", time_range="evening"
    )
    assert result.ok
    assert result.data["date"] == dt.date(2027, 1, 11)
    for slot in result.data["slots"]:
        local = slot["starts_at"].astimezone(KARACHI).time()
        assert dt.time(17) <= local < dt.time(21)


async def test_check_slots_takes_the_day_part_from_the_date_phrase(ctx) -> None:
    """ "tomorrow evening" needs no separate time_range argument."""
    result = await check_slots(ctx, service="Consultation", date="tomorrow evening")
    assert result.ok
    first = result.data["slots"][0]["starts_at"].astimezone(KARACHI).time()
    assert first == dt.time(17, 0)


async def test_check_slots_skips_the_friday_prayer_break(ctx) -> None:
    result = await check_slots(ctx, service="Consultation", date="friday")
    assert result.data["date"] == dt.date(2027, 1, 8)
    starts = [
        s["starts_at"].astimezone(KARACHI).time()
        for s in await _all_slots(ctx, "Consultation", "friday")
    ]
    assert dt.time(12, 15) in starts
    assert dt.time(12, 30) not in starts  # would run into 12:45
    assert dt.time(13, 0) not in starts
    assert dt.time(14, 15) in starts


async def _all_slots(ctx, service: str, date: str):
    """check_slots offers three; this reaches the whole day for assertions."""
    from app.db.repository import practitioners_for_service
    from app.domain.dateparse import parse_day
    from app.tools.booking import _search
    from app.tools.resolve import resolve_service

    found, _ = await resolve_service(ctx.session, ctx.business, service)
    people = await practitioners_for_service(ctx.session, found, None)
    day = parse_day(date, now=ctx.now, tz=ctx.tz)
    slots = await _search(ctx, found, people, day, None)
    return [{"starts_at": s.start} for s in slots]


async def test_check_slots_says_why_sunday_is_empty(ctx) -> None:
    result = await check_slots(ctx, service="Consultation", date="sunday")
    assert not result.ok
    assert result.code is ResultCode.NO_SLOTS
    assert "closed on Sunday" in result.message


async def test_check_slots_says_why_a_holiday_is_empty(ctx) -> None:
    result = await check_slots(ctx, service="Consultation", date="2027-03-23")
    assert not result.ok
    assert "public holiday" in result.message


async def test_check_slots_refuses_a_service_we_do_not_offer(ctx) -> None:
    result = await check_slots(ctx, service="root canal", date="tomorrow")
    assert result.code is ResultCode.SERVICE_UNKNOWN
    assert "Consultation" in result.message  # the caller is told what is on offer


async def test_check_slots_refuses_an_unknown_practitioner(ctx) -> None:
    result = await check_slots(
        ctx, service="Consultation", date="tomorrow", practitioner="Dr. Zubair"
    )
    assert result.code is ResultCode.PRACTITIONER_UNKNOWN


async def test_check_slots_refuses_a_day_it_could_not_read(ctx) -> None:
    result = await check_slots(ctx, service="Consultation", date="sometime soonish")
    assert result.code is ResultCode.INVALID_TIME


async def test_check_slots_honours_a_named_practitioner(ctx) -> None:
    result = await check_slots(
        ctx, service="Consultation", date="tomorrow", practitioner="Dr. Nadia"
    )
    assert result.ok
    nadia = await _practitioner_id(ctx, "Nadia Khan")
    for slot in result.data["slots"]:
        assert slot["practitioner_ids"] == [nadia]


async def _practitioner_id(ctx, name: str) -> int:
    from app.db.models import Practitioner

    return await ctx.session.scalar(select(Practitioner.id).where(Practitioner.name == name))


async def test_a_service_only_one_person_offers_is_limited_to_them(ctx) -> None:
    """Only Dr. Nadia Khan gives vaccinations in the seed."""
    result = await check_slots(ctx, service="vaccine", date="tomorrow")
    assert result.ok
    nadia = await _practitioner_id(ctx, "Nadia Khan")
    assert all(s["practitioner_ids"] == [nadia] for s in result.data["slots"])


async def test_check_slots_reports_the_service_duration(ctx) -> None:
    result = await check_slots(ctx, service="health check", date="tomorrow")
    assert result.data["duration_minutes"] == 40


# ---------------------------------------------------------------------------
# book_appointment
# ---------------------------------------------------------------------------


async def test_booking_writes_a_row(ctx) -> None:
    result = await _book(ctx)
    assert result.ok, result.message
    booking = await ctx.session.scalar(select(Booking))
    assert booking is not None
    assert booking.starts_at == TOMORROW_5PM
    assert booking.status == "booked"
    assert booking.ends_at == TOMORROW_5PM + dt.timedelta(minutes=20)


async def test_booking_reads_back_everything_needed_to_confirm(ctx) -> None:
    """The caller must be able to check each detail from the message alone."""
    result = await _book(ctx)
    assert "Consultation" in result.message
    assert "Ali Raza" in result.message
    assert "Thu 07 Jan, 5:00 pm" in result.message
    assert result.data["booking_id"] > 0
    assert result.data["phone"] == "0300 0000001"


async def test_booking_creates_the_customer_once(ctx) -> None:
    await _book(ctx)
    await _book(ctx, start=karachi(2027, 1, 7, 18, 0))
    # Filtered by business: the salon preset seeds the same people, and the
    # unique constraint is on (business_id, phone), not phone alone.
    customers = (
        await ctx.session.scalars(
            select(Customer)
            .where(Customer.business_id == ctx.business.id)
            .where(Customer.phone == "03000000001")
        )
    ).all()
    assert len(customers) == 1


async def test_a_returning_caller_can_correct_their_name(ctx) -> None:
    await _book(ctx)
    await book_appointment(
        ctx,
        customer_name="Ali Raza Khan",
        phone="0300 0000001",
        service="Consultation",
        start=karachi(2027, 1, 7, 18, 0).isoformat(),
    )
    customer = await ctx.session.scalar(select(Customer).where(Customer.phone == "03000000001"))
    assert customer.name == "Ali Raza Khan"


async def test_booking_accepts_a_spoken_time(ctx) -> None:
    """The model may pass the caller's words rather than an ISO timestamp."""
    result = await _book(ctx, service="Consultation", start=TOMORROW_5PM)
    assert result.ok
    spoken = await book_appointment(ctx, **ALI, service="Follow-up", start="tomorrow at 6 pm")
    assert spoken.ok, spoken.message
    assert spoken.data["starts_at"] == karachi(2027, 1, 7, 18, 0)


async def test_booking_accepts_a_local_iso_timestamp_without_an_offset(ctx) -> None:
    """A bare local timestamp means local time, not UTC."""
    result = await book_appointment(ctx, **ALI, service="Consultation", start="2027-01-07T17:00:00")
    assert result.ok
    assert result.data["starts_at"] == TOMORROW_5PM


async def test_booking_picks_a_free_practitioner_when_none_is_named(ctx) -> None:
    result = await _book(ctx)
    assert result.ok
    assert result.data["practitioner"].startswith("Dr. ")


async def test_booking_honours_a_named_practitioner(ctx) -> None:
    result = await _book(ctx, practitioner="Dr. Bilal")
    assert result.ok
    assert result.data["practitioner"] == "Dr. Bilal Ahmed"


async def test_booking_refuses_a_number_that_is_not_a_mobile(ctx) -> None:
    result = await book_appointment(
        ctx,
        customer_name="Ali Raza",
        phone="not a number",
        service="Consultation",
        start=TOMORROW_5PM.isoformat(),
    )
    assert result.code is ResultCode.INVALID_PHONE
    assert await ctx.session.scalar(select(Booking)) is None


async def test_booking_refuses_an_empty_name(ctx) -> None:
    result = await book_appointment(
        ctx,
        customer_name="   ",
        phone="0300 0000001",
        service="Consultation",
        start=TOMORROW_5PM.isoformat(),
    )
    assert not result.ok
    assert await ctx.session.scalar(select(Booking)) is None


async def test_booking_refuses_a_time_it_could_not_read(ctx) -> None:
    result = await _book(ctx, start=TOMORROW_5PM)
    assert result.ok
    bad = await book_appointment(ctx, **ALI, service="Consultation", start="whenever suits")
    assert bad.code is ResultCode.INVALID_TIME


# ---------------------------------------------------------------------------
# reschedule_appointment
# ---------------------------------------------------------------------------


async def test_rescheduling_moves_the_appointment(ctx) -> None:
    booked = await _book(ctx)
    moved = await reschedule_appointment(
        ctx, booking_id=booked.data["booking_id"], new_start="tomorrow at 6 pm"
    )
    assert moved.ok, moved.message
    assert moved.data["starts_at"] == karachi(2027, 1, 7, 18, 0)
    assert "Thu 07 Jan, 5:00 pm" in moved.message  # where it moved from

    live = (await ctx.session.scalars(select(Booking).where(Booking.status == "booked"))).all()
    assert len(live) == 1
    assert live[0].starts_at == karachi(2027, 1, 7, 18, 0)


async def test_the_demo_move_it_to_six(ctx) -> None:
    """DEMO.md step 3: "actually, move it to 6", identified by phone alone."""
    await _book(ctx)
    moved = await reschedule_appointment(ctx, phone="0300 0000001", new_start="tomorrow at 6 pm")
    assert moved.ok, moved.message
    assert moved.data["when"] == "Thu 07 Jan, 6:00 pm"


async def test_rescheduling_keeps_the_same_practitioner_when_it_can(ctx) -> None:
    booked = await _book(ctx, practitioner="Dr. Bilal")
    moved = await reschedule_appointment(
        ctx, booking_id=booked.data["booking_id"], new_start="tomorrow at 6 pm"
    )
    assert moved.data["practitioner"] == "Dr. Bilal Ahmed"


async def test_rescheduling_by_an_overlapping_amount_works(ctx) -> None:
    """Moving a 20-minute appointment by 10 minutes must not clash with itself.

    The old slot is released inside the same transaction before the new one is
    taken; without that, 17:00 -> 17:10 would be refused as a double booking.
    """
    booked = await _book(ctx)
    moved = await reschedule_appointment(
        ctx,
        booking_id=booked.data["booking_id"],
        new_start=karachi(2027, 1, 7, 17, 10).isoformat(),
    )
    assert moved.ok, moved.message
    assert moved.data["starts_at"] == karachi(2027, 1, 7, 17, 10)


async def test_rescheduling_keeps_the_booking_number(ctx) -> None:
    """The caller was read this number; moving the appointment must not void it.

    Found by driving the tools against a live database: an earlier version
    cancelled the row and inserted a new one, so cancelling afterwards by the
    number the caller had been given failed.
    """
    booked = await _book(ctx)
    bid = booked.data["booking_id"]
    moved = await reschedule_appointment(ctx, booking_id=bid, new_start="tomorrow at 6 pm")
    assert moved.data["booking_id"] == bid

    cancelled = await cancel_appointment(ctx, booking_id=bid)
    assert cancelled.ok, cancelled.message


async def test_rescheduling_leaves_one_row_not_two(ctx) -> None:
    """Staff see one appointment that moved, not a cancellation and a new one."""
    booked = await _book(ctx)
    await reschedule_appointment(
        ctx, booking_id=booked.data["booking_id"], new_start="tomorrow at 6 pm"
    )
    rows = (await ctx.session.scalars(select(Booking))).all()
    assert len(rows) == 1
    assert rows[0].status == "booked"
    assert "Rescheduled from" in rows[0].notes


async def test_rescheduling_to_the_same_time_is_a_no_op(ctx) -> None:
    booked = await _book(ctx)
    again = await reschedule_appointment(
        ctx, booking_id=booked.data["booking_id"], new_start=TOMORROW_5PM.isoformat()
    )
    assert again.ok
    assert "already when it is" in again.message


async def test_rescheduling_an_unknown_booking_is_refused(ctx) -> None:
    result = await reschedule_appointment(ctx, booking_id=9999, new_start="tomorrow at 6 pm")
    assert result.code is ResultCode.BOOKING_NOT_FOUND


async def test_rescheduling_needs_something_to_identify_the_booking(ctx) -> None:
    result = await reschedule_appointment(ctx, new_start="tomorrow at 6 pm")
    assert result.code is ResultCode.BOOKING_NOT_FOUND
    assert "booking number" in result.message


async def test_rescheduling_asks_which_when_a_caller_has_several(ctx) -> None:
    """Guessing would move the wrong appointment, which no apology undoes."""
    await _book(ctx, service="Consultation")
    await _book(ctx, start=karachi(2027, 1, 8, 10, 0), service="Follow-up")
    result = await reschedule_appointment(ctx, phone="0300 0000001", new_start="tomorrow at 6 pm")
    assert result.code is ResultCode.AMBIGUOUS_BOOKING
    assert len(result.data["bookings"]) == 2
    assert "Which one?" in result.message


# ---------------------------------------------------------------------------
# cancel_appointment
# ---------------------------------------------------------------------------


async def test_cancelling_marks_the_row_rather_than_deleting_it(ctx) -> None:
    booked = await _book(ctx)
    result = await cancel_appointment(ctx, booking_id=booked.data["booking_id"])
    assert result.ok

    booking = await ctx.session.scalar(select(Booking))
    assert booking is not None, "staff must still see that it existed"
    assert booking.status == "cancelled"


async def test_cancelling_frees_the_slot(ctx) -> None:
    booked = await _book(ctx)
    await cancel_appointment(ctx, booking_id=booked.data["booking_id"])
    again = await _book(ctx)
    assert again.ok, again.message


async def test_cancelling_by_phone_works_for_a_single_booking(ctx) -> None:
    await _book(ctx)
    result = await cancel_appointment(ctx, phone="0300 0000001")
    assert result.ok
    assert result.data["status"] == "cancelled"


async def test_cancelling_an_already_cancelled_booking_is_refused(ctx) -> None:
    booked = await _book(ctx)
    await cancel_appointment(ctx, booking_id=booked.data["booking_id"])
    again = await cancel_appointment(ctx, booking_id=booked.data["booking_id"])
    assert again.code is ResultCode.BOOKING_NOT_FOUND


async def test_cancelling_with_nothing_to_cancel_is_refused(ctx) -> None:
    result = await cancel_appointment(ctx, phone="0300 0000009")
    assert result.code is ResultCode.BOOKING_NOT_FOUND


# ---------------------------------------------------------------------------
# list_my_appointments
# ---------------------------------------------------------------------------


async def test_listing_shows_upcoming_appointments(ctx) -> None:
    await _book(ctx)
    await _book(ctx, start=karachi(2027, 1, 8, 10, 0), service="Follow-up")
    result = await list_my_appointments(ctx, phone="0300 0000001")
    assert result.ok
    assert len(result.data["bookings"]) == 2
    assert result.data["bookings"][0]["starts_at"] < result.data["bookings"][1]["starts_at"]


async def test_listing_hides_cancelled_appointments(ctx) -> None:
    booked = await _book(ctx)
    await cancel_appointment(ctx, booking_id=booked.data["booking_id"])
    result = await list_my_appointments(ctx, phone="0300 0000001")
    assert result.code is ResultCode.NOTHING_TO_SHOW


async def test_listing_hides_appointments_already_past(ctx) -> None:
    """Seeded history exists; "my appointments" means what is still to come."""
    from app.seed import seed

    await seed(ctx.session, today=ctx.today)
    result = await list_my_appointments(ctx, phone="0300 0000001")
    if result.ok:
        for booking in result.data["bookings"]:
            assert booking["starts_at"] > ctx.now


async def test_listing_refuses_a_bad_number(ctx) -> None:
    result = await list_my_appointments(ctx, phone="12345")
    assert result.code is ResultCode.INVALID_PHONE


async def test_listing_an_unknown_number_says_so_politely(ctx) -> None:
    result = await list_my_appointments(ctx, phone="0300 0000099")
    assert result.code is ResultCode.NOTHING_TO_SHOW
    assert result.data["bookings"] == []


# ---------------------------------------------------------------------------
# get_business_info
# ---------------------------------------------------------------------------


async def test_business_info_has_what_the_system_prompt_needs(ctx) -> None:
    result = await get_business_info(ctx)
    assert result.ok
    data = result.data
    assert data["name"] == "Shifa Family Clinic"
    assert "Karachi" in data["address"]
    assert data["timezone"] == "Asia/Karachi"
    assert data["today"] == dt.date(2027, 1, 6)
    assert len(data["practitioners"]) == 3
    assert {s["name"] for s in data["services"]} == {
        "Consultation",
        "Follow-up",
        "Health check",
        "Vaccination",
    }


async def test_business_info_names_the_prayer_break(ctx) -> None:
    result = await get_business_info(ctx)
    pause = result.data["breaks"][0]
    assert pause["weekday"] == "Friday"
    assert pause["reason"] == "Jummah prayer"
    assert pause["from"] == dt.time(12, 45)


async def test_business_info_lists_closed_days(ctx) -> None:
    result = await get_business_info(ctx)
    assert result.data["closed_on"] == ["Sunday"]


async def test_business_info_prices_every_service(ctx) -> None:
    result = await get_business_info(ctx)
    assert all(s["price"] > 0 for s in result.data["services"])
    assert result.data["currency"] == "PKR"


async def test_business_info_only_shows_holidays_still_ahead(ctx) -> None:
    result = await get_business_info(ctx)
    assert result.data["holidays"]
    assert all(h["date"] >= ctx.today for h in result.data["holidays"])


async def test_the_salon_preset_answers_for_itself(salon_ctx) -> None:
    result = await get_business_info(salon_ctx)
    assert result.data["name"] == "Gloss & Co Salon"
    assert result.data["kind"] == "salon"
    assert result.data["closed_on"] == ["Monday"]
    assert "Hair colour" in {s["name"] for s in result.data["services"]}


# ---------------------------------------------------------------------------
# create_callback_request
# ---------------------------------------------------------------------------


async def test_a_callback_is_recorded_for_staff(ctx) -> None:
    result = await create_callback_request(
        ctx,
        phone="0300 0000001",
        reason="Asked whether we accept her insurance plan.",
        customer_name="Ali Raza",
    )
    assert result.ok
    request = await ctx.session.scalar(
        select(CallbackRequest).where(CallbackRequest.id == result.data["callback_id"])
    )
    assert request.status == "open"
    assert request.phone == "03000000001"
    assert "insurance" in request.reason


async def test_a_callback_needs_a_reason(ctx) -> None:
    result = await create_callback_request(ctx, phone="0300 0000001", reason="  ")
    assert not result.ok


async def test_a_callback_needs_a_real_number(ctx) -> None:
    result = await create_callback_request(ctx, phone="abc", reason="Insurance query")
    assert result.code is ResultCode.INVALID_PHONE


# ---------------------------------------------------------------------------
# The result envelope
# ---------------------------------------------------------------------------


async def test_every_result_survives_json(ctx) -> None:
    """Results go into `tool_result` blocks, so they must serialise."""
    results = [
        await check_slots(ctx, service="Consultation", date="tomorrow"),
        await check_slots(ctx, service="root canal", date="tomorrow"),
        await get_business_info(ctx),
        await _book(ctx),
        await list_my_appointments(ctx, phone="0300 0000001"),
    ]
    for result in results:
        decoded = json.loads(result.to_json())
        assert set(decoded) == {"ok", "code", "message", "data"}
        assert isinstance(decoded["message"], str) and decoded["message"]


async def test_a_refusal_carries_a_code_a_caller_can_act_on(ctx) -> None:
    result = await check_slots(ctx, service="root canal", date="tomorrow")
    assert result.ok is False
    assert result.code is ResultCode.SERVICE_UNKNOWN
    assert json.loads(result.to_json())["code"] == "service_unknown"


async def test_messages_are_short_enough_to_speak(ctx) -> None:
    """These are read aloud; a paragraph is not an answer on a phone call."""
    for result in (
        await check_slots(ctx, service="Consultation", date="tomorrow"),
        await check_slots(ctx, service="Consultation", date="sunday"),
        await _book(ctx),
    ):
        assert len(result.message) < 160, result.message
