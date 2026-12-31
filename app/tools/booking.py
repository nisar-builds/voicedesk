"""The booking tools.

Every rule the assistant must obey is enforced here:

* nothing in the past, and nothing inside the lead time;
* nothing outside opening hours, holidays and the Friday prayer break
  included;
* no double booking — checked inside the transaction that writes, with the
  PostgreSQL exclusion constraint behind it as the backstop.

None of that is asked of the system prompt. A model that invents a time, skips
the read-back or mishears a date gets a refusal with a code, not a booking.

The write tools here perform the write. The *confirm-before-act* step that
shows a caller the details first and waits for a yes is a separate layer
(Phase 3) wrapped around these functions, so the rules and the conversational
etiquette can be tested apart from each other.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.db.models import Booking, CallbackRequest, Customer, Practitioner, Service
from app.db.repository import busy_between, practitioners_for_service
from app.domain.dateparse import parse_when
from app.domain.slots import free_slots, overlaps, within_opening_hours
from app.domain.timeutil import format_local, local_time, to_utc
from app.tools.context import ToolContext
from app.tools.resolve import (
    format_phone,
    normalise_phone,
    resolve_practitioner,
    resolve_service,
    upcoming_bookings_for_phone,
)
from app.tools.results import ResultCode, ToolResult

__all__ = [
    "book_appointment",
    "cancel_appointment",
    "check_slots",
    "create_callback_request",
    "get_business_info",
    "list_my_appointments",
    "reschedule_appointment",
]

# How many free times to offer at once. Two or three is what a person can hold
# in their head on a phone call; a list of twenty is unusable spoken aloud.
MAX_OFFERED_SLOTS = 3
WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Rescheduling reads the booking's customer and the service's practitioners.
# Under asyncio a lazy load raises MissingGreenlet rather than quietly issuing
# a query, so everything the write path touches is loaded up front.
_BOOKING_LOADS = (
    selectinload(Booking.customer),
    selectinload(Booking.practitioner),
    selectinload(Booking.service).selectinload(Service.practitioners),
)


def _describe(booking: Booking, ctx: ToolContext) -> dict:
    return {
        "booking_id": booking.id,
        "service": booking.service.name,
        "practitioner": f"{booking.practitioner.title} {booking.practitioner.name}".strip(),
        "practitioner_id": booking.practitioner_id,
        "starts_at": booking.starts_at,
        "when": format_local(booking.starts_at, ctx.tz),
        "duration_minutes": booking.service.duration_minutes,
        "status": booking.status,
    }


def _unknown_service(said: str, services: list[Service]) -> ToolResult:
    names = [s.name for s in services]
    return ToolResult.failure(
        ResultCode.SERVICE_UNKNOWN,
        f"I don't offer '{said}'. I can book: {', '.join(names)}.",
        asked_for=said,
        available=names,
    )


# ---------------------------------------------------------------------------
# check_slots
# ---------------------------------------------------------------------------


async def check_slots(
    ctx: ToolContext,
    *,
    service: str,
    date: str,
    time_range: str | None = None,
    practitioner: str | None = None,
) -> ToolResult:
    """Free appointment times.

    Args:
        service: what the caller asked for, in their words.
        date: when, in their words — "tomorrow", "next Monday", "2027-01-11".
        time_range: optionally narrower — "evening", "after 3", "morning".
        practitioner: optionally a named doctor or stylist.
    """
    found, services = await resolve_service(ctx.session, ctx.business, service)
    if found is None:
        return _unknown_service(service, services)

    person, was_named = await resolve_practitioner(ctx.session, ctx.business, practitioner)
    if was_named and person is None:
        return ToolResult.failure(
            ResultCode.PRACTITIONER_UNKNOWN,
            f"I can't find anyone called {practitioner}.",
            asked_for=practitioner,
        )

    parsed = parse_when(date, now=ctx.now, tz=ctx.tz)
    day = parsed.day
    if day is None:
        return ToolResult.failure(
            ResultCode.INVALID_TIME,
            f"I didn't catch which day '{date}' means.",
            asked_for=date,
        )

    window = parsed.time_range
    if time_range:
        narrowed = parse_when(time_range, now=ctx.now, tz=ctx.tz)
        if narrowed.time_range is not None:
            window = narrowed.time_range
        elif narrowed.start is not None:
            # An exact time was given where a range was expected ("at 5"):
            # search the hour from there so a near miss can still be offered.
            window = (narrowed.start, _add_minutes(narrowed.start, 60))

    people = await practitioners_for_service(ctx.session, found, person.name if person else None)
    if person is not None:
        people = [p for p in people if p.id == person.id]
    if not people:
        return ToolResult.failure(
            ResultCode.NO_SLOTS,
            f"Nobody here does {found.name} at the moment.",
            service=found.name,
        )

    slots = await _search(ctx, found, people, day, window)
    if not slots:
        return ToolResult.failure(
            ResultCode.NO_SLOTS,
            _nothing_free_because(ctx, day, window, found),
            service=found.name,
            date=day,
            **({"time_range": [window[0], window[1]]} if window else {}),
        )

    offered = slots[:MAX_OFFERED_SLOTS]
    times = [format_local(s.start, ctx.tz) for s in offered]
    return ToolResult.success(
        f"{found.name} is free at {_join(times)}.",
        service=found.name,
        duration_minutes=found.duration_minutes,
        date=day,
        slots=[
            {
                "starts_at": s.start,
                "when": format_local(s.start, ctx.tz),
                "practitioner_ids": list(s.practitioner_ids),
            }
            for s in offered
        ],
        total_free=len(slots),
    )


async def _search(ctx, service, people, day, window):
    ids = [p.id for p in people]
    day_start = to_utc(day, dt.time(0), ctx.tz)
    return free_slots(
        schedule=ctx.schedule,
        day=day,
        duration_minutes=service.duration_minutes,
        practitioner_ids=ids,
        busy=await busy_between(
            ctx.session, ctx.business, day_start, day_start + dt.timedelta(days=1), ids
        ),
        now=ctx.now,
        granularity_minutes=ctx.settings.slot_granularity_minutes,
        lead_minutes=ctx.settings.booking_lead_minutes,
        time_range=window,
    )


def _nothing_free_because(ctx: ToolContext, day: dt.date, window, service) -> str:
    """Say *why* there is nothing, not just that there is nothing.

    "We're closed on Sunday" is useful; "no slots" makes the caller try again
    with the same question.
    """
    if ctx.schedule.is_holiday(day):
        return f"We're closed on {day:%A %d %B} for a public holiday."
    if not any(o.weekday == day.weekday() for o in ctx.schedule.opening_hours):
        return f"We're closed on {WEEKDAY_NAMES[day.weekday()]}s."
    if day < ctx.today:
        return f"{day:%A %d %B} has already passed."
    if window is not None:
        return f"Nothing free for {service.name} in that part of {day:%A %d %B}."
    return f"We're fully booked for {service.name} on {day:%A %d %B}."


def _add_minutes(clock: dt.time, minutes: int) -> dt.time:
    total = min(clock.hour * 60 + clock.minute + minutes, 24 * 60 - 1)
    return dt.time(total // 60, total % 60)


def _join(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} or {items[-1]}"


# ---------------------------------------------------------------------------
# Validating a requested start
# ---------------------------------------------------------------------------


def _resolve_start(ctx: ToolContext, said: str) -> dt.datetime | None:
    """A caller's or the model's start time, as a UTC instant.

    Accepts an ISO-8601 timestamp — which is what the model passes back after
    `check_slots` offered it — or a phrase, which is what it passes when the
    caller named a time directly.
    """
    text = (said or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        pass
    else:
        if parsed.tzinfo is None:
            # A bare "2027-01-07T17:00" means local time to the caller.
            parsed = parsed.replace(tzinfo=ctx.tz)
        return parsed.astimezone(dt.UTC)

    when = parse_when(text, now=ctx.now, tz=ctx.tz)
    if when.start is None:
        return None
    return to_utc(when.day or ctx.today, when.start, ctx.tz)


def _check_bookable(ctx: ToolContext, start: dt.datetime, end: dt.datetime) -> ToolResult | None:
    """The two rules that need no database. Returns None when the time is fine."""
    earliest = ctx.now + dt.timedelta(minutes=ctx.settings.booking_lead_minutes)
    if start < earliest:
        if start < ctx.now:
            return ToolResult.failure(
                ResultCode.IN_THE_PAST,
                f"{format_local(start, ctx.tz)} has already passed.",
                starts_at=start,
            )
        return ToolResult.failure(
            ResultCode.IN_THE_PAST,
            f"{format_local(start, ctx.tz)} is too soon — I need at least "
            f"{ctx.settings.booking_lead_minutes} minutes' notice.",
            starts_at=start,
        )

    if not within_opening_hours(ctx.schedule, start, end):
        return ToolResult.failure(
            ResultCode.OUTSIDE_OPENING_HOURS,
            _closed_because(ctx, start, end),
            starts_at=start,
        )
    return None


def _closed_because(ctx: ToolContext, start: dt.datetime, end: dt.datetime) -> str:
    day = start.astimezone(ctx.tz).date()
    if ctx.schedule.is_holiday(day):
        return f"We're closed on {day:%A %d %B} for a public holiday."
    if not any(o.weekday == day.weekday() for o in ctx.schedule.opening_hours):
        return f"We're closed on {WEEKDAY_NAMES[day.weekday()]}s."

    start_clock, end_clock = local_time(start, ctx.tz), local_time(end, ctx.tz)
    for pause in ctx.schedule.breaks:
        if (
            pause.weekday == day.weekday()
            and start_clock < pause.ends_at
            and end_clock > pause.starts_at
        ):
            return (
                f"We're closed {pause.starts_at:%H:%M} to {pause.ends_at:%H:%M} "
                f"on {WEEKDAY_NAMES[day.weekday()]}s for {pause.reason}."
            )

    # Name the hours. "Outside our opening hours" makes a caller guess; "we're
    # open until 7 pm" tells them what to ask for instead, and an appointment
    # that would overrun closing is the commonest way to land here.
    windows = sorted(
        (o for o in ctx.schedule.opening_hours if o.weekday == day.weekday()),
        key=lambda o: o.opens_at,
    )
    if windows:
        opens, closes = windows[0].opens_at, windows[-1].closes_at
        if start_clock < closes and end_clock > closes:
            return (
                f"That would run past closing — on {WEEKDAY_NAMES[day.weekday()]}s "
                f"we close at {closes:%H:%M}."
            )
        return f"On {WEEKDAY_NAMES[day.weekday()]}s we're open {opens:%H:%M} to {closes:%H:%M}."
    return f"{format_local(start, ctx.tz)} is outside our opening hours."


# ---------------------------------------------------------------------------
# book_appointment
# ---------------------------------------------------------------------------


async def book_appointment(
    ctx: ToolContext,
    *,
    customer_name: str,
    phone: str,
    service: str,
    start: str,
    practitioner: str | None = None,
) -> ToolResult:
    """Make an appointment.

    Args:
        customer_name: the caller's name.
        phone: their mobile number.
        service: what they want booked.
        start: when — an ISO timestamp from `check_slots`, or a phrase.
        practitioner: optionally who with.
    """
    normalised_phone = normalise_phone(phone)
    if normalised_phone is None:
        return ToolResult.failure(
            ResultCode.INVALID_PHONE,
            f"'{phone}' doesn't look like a mobile number.",
            asked_for=phone,
        )
    if not (customer_name or "").strip():
        return ToolResult.failure(ResultCode.INVALID_PHONE, "I need a name for the appointment.")

    found, services = await resolve_service(ctx.session, ctx.business, service)
    if found is None:
        return _unknown_service(service, services)

    person, was_named = await resolve_practitioner(ctx.session, ctx.business, practitioner)
    if was_named and person is None:
        return ToolResult.failure(
            ResultCode.PRACTITIONER_UNKNOWN,
            f"I can't find anyone called {practitioner}.",
            asked_for=practitioner,
        )

    when = _resolve_start(ctx, start)
    if when is None:
        return ToolResult.failure(
            ResultCode.INVALID_TIME, f"I didn't catch the time '{start}'.", asked_for=start
        )
    end = when + dt.timedelta(minutes=found.duration_minutes)

    refusal = _check_bookable(ctx, when, end)
    if refusal is not None:
        return refusal

    candidates = await practitioners_for_service(
        ctx.session, found, person.name if person else None
    )
    if person is not None:
        candidates = [p for p in candidates if p.id == person.id]
    if not candidates:
        return ToolResult.failure(
            ResultCode.NO_SLOTS,
            f"Nobody here does {found.name}.",
            service=found.name,
        )

    customer = await _upsert_customer(ctx, customer_name, normalised_phone)

    taken = await _book_one(ctx, found, candidates, customer, when, end)
    if taken is None:
        named = f"{person.title} {person.name}".strip() if person is not None else None
        return await _slot_taken(ctx, found.id, when, asked_for=named)

    await ctx.commit()
    await ctx.session.refresh(taken, ["service", "practitioner"])
    details = _describe(taken, ctx)
    return ToolResult.success(
        f"Booked: {found.name} with {details['practitioner']}, "
        f"{details['when']}, for {customer.name}.",
        **details,
        customer_name=customer.name,
        phone=format_phone(customer.phone),
    )


async def _book_one(ctx, service, candidates, customer, start, end) -> Booking | None:
    """Insert the appointment, or return None if every candidate is busy.

    No double booking, layer 2 of 2. The practitioner's row is locked for the
    rest of the transaction before availability is re-checked, so a second
    request for the same person waits rather than reading a free slot that is
    about to be taken. On PostgreSQL the exclusion constraint is still there
    underneath; an `IntegrityError` from it is treated as the same refusal,
    which is what makes this safe even against a writer that skipped the lock.

    SQLAlchemy emits no `FOR UPDATE` on SQLite, which serialises writers
    anyway; there the re-check alone is the guard.

    The insert runs inside a SAVEPOINT. A constraint violation then undoes only
    that attempt, leaving the surrounding transaction intact — which is what
    lets a reschedule release the old slot first and still recover if the new
    one turns out to be taken.
    """
    service_id = service.id
    for person_id in [p.id for p in candidates]:
        if await _is_free(ctx, person_id, start, end) is False:
            continue

        booking = Booking(
            business_id=ctx.business.id,
            practitioner_id=person_id,
            service_id=service_id,
            customer_id=customer.id,
            starts_at=start,
            ends_at=end,
            status="booked",
        )
        savepoint = await ctx.session.begin_nested()
        ctx.session.add(booking)
        try:
            await ctx.session.flush()
        except IntegrityError:
            await savepoint.rollback()
            continue
        # Released on success as well as on failure. Leaving it open happens to
        # work when a commit follows, but not when this runs inside another
        # savepoint — which is exactly what the gateway's preview does.
        await savepoint.commit()
        return booking
    return None


async def _is_free(
    ctx: ToolContext,
    practitioner_id: int,
    start: dt.datetime,
    end: dt.datetime,
    *,
    exclude_booking_id: int | None = None,
) -> bool:
    """Is this person free for this window, right now, inside this transaction?

    The practitioner's row is locked first, so a second request for the same
    person waits here rather than reading a slot that is about to be taken.
    SQLAlchemy emits no `FOR UPDATE` on SQLite, which serialises writers anyway.
    """
    await ctx.session.execute(
        select(Practitioner.id).where(Practitioner.id == practitioner_id).with_for_update()
    )
    clashes = await busy_between(
        ctx.session,
        ctx.business,
        start,
        end,
        [practitioner_id],
        exclude_booking_id=exclude_booking_id,
    )
    return not any(overlaps(start, end, b.start, b.end) for b in clashes)


async def _free_practitioner(
    ctx: ToolContext,
    practitioner_ids: list[int],
    start: dt.datetime,
    end: dt.datetime,
    *,
    exclude_booking_id: int | None = None,
) -> int | None:
    """The first of these people who is free, in the order given."""
    for person_id in practitioner_ids:
        if await _is_free(ctx, person_id, start, end, exclude_booking_id=exclude_booking_id):
            return person_id
    return None


async def _slot_taken(
    ctx: ToolContext,
    service_id: int,
    start: dt.datetime,
    *,
    asked_for: str | None = None,
) -> ToolResult:
    """Refuse a taken slot, and offer the nearest alternatives.

    `asked_for` is the practitioner the caller named, if any. When they named
    someone and that time is free with a colleague, say that — it is the most
    useful thing a receptionist can offer, and it keeps the refusal from
    proposing the very time it has just refused.

    The service is re-loaded by id through an awaited query: this is also the
    path taken after a rollback, where every ORM object has been expired and an
    attribute read would attempt lazy IO.
    """
    service = await ctx.session.scalar(
        select(Service).options(selectinload(Service.practitioners)).where(Service.id == service_id)
    )
    candidates = await practitioners_for_service(ctx.session, service, None)
    day = start.astimezone(ctx.tz).date()
    said = format_local(start, ctx.tz)

    alternatives = await _search(ctx, service, candidates, day, None)
    same_time = next((s for s in alternatives if s.start == start), None)
    if asked_for is not None and same_time is not None:
        # One name, not a list: this is read aloud, and "Dr. Bilal is free then"
        # is an answer a caller can say yes to.
        other = next(p for p in candidates if p.id in same_time.practitioner_ids)
        with_whom = f"{other.title} {other.name}".strip()
        return ToolResult.failure(
            ResultCode.SLOT_TAKEN,
            f"{asked_for} is booked at {said}, but {with_whom} is free then.",
            starts_at=start,
            alternatives=[
                {
                    "starts_at": start,
                    "when": said,
                    "practitioner_ids": list(same_time.practitioner_ids),
                }
            ],
        )

    # Never offer the time just refused back to the caller.
    nearest = sorted(
        (s for s in alternatives if s.start != start), key=lambda s: abs(s.start - start)
    )[:2]
    if nearest:
        times = _join([format_local(s.start, ctx.tz) for s in nearest])
        return ToolResult.failure(
            ResultCode.SLOT_TAKEN,
            f"{said} has just been taken. I have {times}.",
            starts_at=start,
            alternatives=[
                {"starts_at": s.start, "when": format_local(s.start, ctx.tz)} for s in nearest
            ],
        )
    return ToolResult.failure(
        ResultCode.SLOT_TAKEN,
        f"{said} has just been taken, and I have nothing else that day.",
        starts_at=start,
        alternatives=[],
    )


async def _upsert_customer(ctx: ToolContext, name: str, phone: str) -> Customer:
    """Find the caller by number, or create them; a new name wins."""
    customer = await ctx.session.scalar(
        select(Customer)
        .where(Customer.business_id == ctx.business.id)
        .where(Customer.phone == phone)
    )
    if customer is None:
        customer = Customer(business_id=ctx.business.id, name=name.strip(), phone=phone)
        ctx.session.add(customer)
        await ctx.session.flush()
    elif name.strip() and customer.name != name.strip():
        customer.name = name.strip()
    return customer


# ---------------------------------------------------------------------------
# Finding an existing booking
# ---------------------------------------------------------------------------


async def _find_booking(
    ctx: ToolContext, booking_id: int | str | None, phone: str | None
) -> tuple[Booking | None, ToolResult | None]:
    """Locate the appointment a caller means, by id or by number.

    A number with exactly one upcoming appointment is unambiguous. More than
    one, and the caller is asked which — guessing would cancel the wrong
    appointment, and that is not recoverable by apologising.
    """
    if booking_id not in (None, ""):
        try:
            wanted = int(booking_id)
        except (TypeError, ValueError):
            return None, ToolResult.failure(
                ResultCode.BOOKING_NOT_FOUND,
                f"'{booking_id}' isn't a booking number.",
                asked_for=booking_id,
            )
        booking = await ctx.session.scalar(
            select(Booking)
            .options(*_BOOKING_LOADS)
            .where(Booking.id == wanted)
            .where(Booking.business_id == ctx.business.id)
        )
        if booking is None or booking.status != "booked":
            return None, ToolResult.failure(
                ResultCode.BOOKING_NOT_FOUND,
                f"I can't find a live booking numbered {wanted}.",
                asked_for=wanted,
            )
        return booking, None

    if not phone:
        return None, ToolResult.failure(
            ResultCode.BOOKING_NOT_FOUND,
            "I need either the booking number or the mobile number it was made under.",
        )
    if normalise_phone(phone) is None:
        return None, ToolResult.failure(
            ResultCode.INVALID_PHONE,
            f"'{phone}' doesn't look like a mobile number.",
            asked_for=phone,
        )

    upcoming = await upcoming_bookings_for_phone(ctx.session, ctx.business, phone, ctx.now)
    if not upcoming:
        return None, ToolResult.failure(
            ResultCode.BOOKING_NOT_FOUND,
            f"I have no upcoming appointments for {format_phone(phone)}.",
            phone=format_phone(phone),
        )
    if len(upcoming) > 1:
        described = [_describe(b, ctx) for b in upcoming]
        listed = _join([f"{d['service']} on {d['when']}" for d in described])
        return None, ToolResult.failure(
            ResultCode.AMBIGUOUS_BOOKING,
            f"You have {listed}. Which one?",
            bookings=described,
        )
    return upcoming[0], None


# ---------------------------------------------------------------------------
# reschedule_appointment
# ---------------------------------------------------------------------------


async def reschedule_appointment(
    ctx: ToolContext,
    *,
    new_start: str,
    booking_id: int | str | None = None,
    phone: str | None = None,
) -> ToolResult:
    """Move an appointment.

    Identify it by `booking_id`, or by `phone` when the caller has exactly one
    upcoming appointment.
    """
    booking, refusal = await _find_booking(ctx, booking_id, phone)
    if refusal is not None:
        return refusal
    assert booking is not None

    when = _resolve_start(ctx, new_start)
    if when is None:
        return ToolResult.failure(
            ResultCode.INVALID_TIME,
            f"I didn't catch the new time '{new_start}'.",
            asked_for=new_start,
        )
    end = when + dt.timedelta(minutes=booking.service.duration_minutes)

    if when == booking.starts_at:
        return ToolResult.success(
            f"That's already when it is: {format_local(when, ctx.tz)}.",
            **_describe(booking, ctx),
        )

    refusal = _check_bookable(ctx, when, end)
    if refusal is not None:
        return refusal

    was = format_local(booking.starts_at, ctx.tz)
    service_id = booking.service_id
    candidates = await practitioners_for_service(ctx.session, booking.service, None)

    # The appointment is MOVED, not cancelled and re-made, so it keeps its
    # booking number — the caller was read that number, and a reschedule must
    # not silently invalidate it.
    #
    # The caller's own practitioner is tried first; the search excludes this
    # appointment, so moving it by less than its own length is not a clash with
    # itself. On PostgreSQL the exclusion constraint checks the row's new range
    # against the others, so the UPDATE is covered too.
    chosen = await _free_practitioner(
        ctx,
        [p.id for p in candidates if p.id == booking.practitioner_id]
        + [p.id for p in candidates if p.id != booking.practitioner_id],
        when,
        end,
        exclude_booking_id=booking.id,
    )
    if chosen is None:
        return await _slot_taken(ctx, service_id, when)

    # The move happens inside a savepoint so that the exclusion constraint
    # firing undoes this appointment's change and nothing else. A bare
    # `session.rollback()` here would discard the whole transaction, which
    # matters when this is running inside the gateway's preview savepoint.
    savepoint = await ctx.session.begin_nested()
    booking.practitioner_id = chosen
    booking.starts_at = when
    booking.ends_at = end
    booking.notes = f"Rescheduled from {was}."
    try:
        await ctx.session.flush()
    except IntegrityError:
        # The backstop fired: someone took the slot between the check and the
        # write. Nothing is saved, so the caller still has their appointment.
        await savepoint.rollback()
        return await _slot_taken(ctx, service_id, when)
    await savepoint.commit()
    await ctx.commit()

    await ctx.session.refresh(booking, ["service", "practitioner"])
    details = _describe(booking, ctx)
    return ToolResult.success(
        f"Moved from {was} to {details['when']}.",
        **details,
        previous_when=was,
    )


# ---------------------------------------------------------------------------
# cancel_appointment
# ---------------------------------------------------------------------------


async def cancel_appointment(
    ctx: ToolContext,
    *,
    booking_id: int | str | None = None,
    phone: str | None = None,
) -> ToolResult:
    """Cancel an appointment, by booking number or by mobile number.

    The row is marked cancelled rather than deleted: staff need to see that
    the appointment existed, and the exclusion constraint ignores non-live
    rows so the slot is genuinely free again.
    """
    booking, refusal = await _find_booking(ctx, booking_id, phone)
    if refusal is not None:
        return refusal
    assert booking is not None

    details = _describe(booking, ctx)
    booking.status = "cancelled"
    await ctx.commit()
    return ToolResult.success(
        f"Cancelled: {details['service']} on {details['when']}.",
        **{**details, "status": "cancelled"},
    )


# ---------------------------------------------------------------------------
# list_my_appointments
# ---------------------------------------------------------------------------


async def list_my_appointments(ctx: ToolContext, *, phone: str) -> ToolResult:
    """Everything still to come for one mobile number."""
    if normalise_phone(phone) is None:
        return ToolResult.failure(
            ResultCode.INVALID_PHONE,
            f"'{phone}' doesn't look like a mobile number.",
            asked_for=phone,
        )

    upcoming = await upcoming_bookings_for_phone(ctx.session, ctx.business, phone, ctx.now)
    if not upcoming:
        return ToolResult.failure(
            ResultCode.NOTHING_TO_SHOW,
            f"I have no upcoming appointments for {format_phone(phone)}.",
            phone=format_phone(phone),
            bookings=[],
        )

    described = [_describe(b, ctx) for b in upcoming]
    return ToolResult.success(
        _join([f"{d['service']} on {d['when']}" for d in described]) + ".",
        phone=format_phone(phone),
        bookings=described,
    )


# ---------------------------------------------------------------------------
# get_business_info
# ---------------------------------------------------------------------------


async def get_business_info(ctx: ToolContext) -> ToolResult:
    """Hours, address and prices — what the system prompt is built from."""
    business = ctx.business
    await ctx.session.refresh(
        business, ["services", "practitioners", "opening_hours", "breaks", "holidays"]
    )

    hours: dict[str, list[str]] = {}
    for window in sorted(business.opening_hours, key=lambda h: (h.weekday, h.opens_at)):
        hours.setdefault(WEEKDAY_NAMES[window.weekday], []).append(
            f"{window.opens_at:%H:%M}-{window.closes_at:%H:%M}"
        )
    closed = [name for name in WEEKDAY_NAMES if name not in hours]

    upcoming_holidays = sorted(
        (h for h in business.holidays if h.day >= ctx.today), key=lambda h: h.day
    )[:4]

    return ToolResult.success(
        f"{business.name}, {business.address}.",
        name=business.name,
        kind=business.kind,
        address=business.address,
        phone=business.phone,
        timezone=business.timezone,
        currency=business.currency,
        today=ctx.today,
        now=format_local(ctx.now, ctx.tz),
        opening_hours=hours,
        closed_on=closed,
        breaks=[
            {
                "weekday": WEEKDAY_NAMES[b.weekday],
                "from": b.starts_at,
                "to": b.ends_at,
                "reason": b.reason,
            }
            for b in business.breaks
        ],
        services=[
            {
                "name": s.name,
                "duration_minutes": s.duration_minutes,
                "price": float(s.price),
                "description": s.description,
            }
            for s in sorted(business.services, key=lambda s: s.name)
        ],
        practitioners=[
            f"{p.title} {p.name}".strip()
            for p in sorted(business.practitioners, key=lambda p: p.name)
            if p.active
        ],
        holidays=[{"date": h.day, "name": h.name} for h in upcoming_holidays],
    )


# ---------------------------------------------------------------------------
# create_callback_request
# ---------------------------------------------------------------------------


async def create_callback_request(
    ctx: ToolContext, *, phone: str, reason: str, customer_name: str = ""
) -> ToolResult:
    """Ask a human to ring the caller back.

    The assistant's escape hatch: when a question is outside what these tools
    can do, it says so and leaves a note rather than improvising an answer.
    """
    normalised = normalise_phone(phone)
    if normalised is None:
        return ToolResult.failure(
            ResultCode.INVALID_PHONE,
            f"'{phone}' doesn't look like a mobile number.",
            asked_for=phone,
        )
    if not (reason or "").strip():
        return ToolResult.failure(
            ResultCode.INVALID_TIME, "I need to note down what the call is about."
        )

    request = CallbackRequest(
        business_id=ctx.business.id,
        customer_name=(customer_name or "").strip(),
        phone=normalised,
        reason=reason.strip(),
        status="open",
    )
    ctx.session.add(request)
    await ctx.commit()
    return ToolResult.success(
        f"Noted — someone will call {format_phone(normalised)} back.",
        callback_id=request.id,
        phone=format_phone(normalised),
        reason=request.reason,
        customer_name=request.customer_name,
    )
