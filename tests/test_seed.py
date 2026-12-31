"""The seed must produce a diary that obeys its own rules.

Seeding lays bookings down through `free_slots`, so these tests double as an
end-to-end check on the slot engine against real rows: if the engine ever
offers a time outside opening hours, inside the Jummah break or on a holiday,
it shows up here as bad data rather than as a subtle demo bug.
"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Booking, Business, CallbackRequest, Practitioner, Service
from app.db.repository import load_schedule
from app.domain.slots import overlaps, within_opening_hours
from app.domain.timeutil import local_date, local_time
from app.seed import CLINIC, SALON, seed
from tests.factories import KARACHI

# A fixed Wednesday, so the seeded window never shifts between runs.
TODAY = dt.date(2027, 1, 6)


@pytest.fixture
async def seeded(session: AsyncSession) -> AsyncSession:
    await seed(session, today=TODAY)
    return session


async def test_both_businesses_are_seeded(seeded: AsyncSession) -> None:
    slugs = sorted((await seeded.scalars(select(Business.slug))).all())
    assert slugs == ["clinic", "salon"]


async def test_the_clinic_has_three_practitioners(seeded: AsyncSession) -> None:
    clinic = await seeded.scalar(select(Business).where(Business.slug == "clinic"))
    people = (
        await seeded.scalars(select(Practitioner).where(Practitioner.business_id == clinic.id))
    ).all()
    assert len(people) == 3
    assert all(p.title == "Dr." for p in people)


async def test_services_carry_the_durations_from_the_brief(seeded: AsyncSession) -> None:
    clinic = await seeded.scalar(select(Business).where(Business.slug == "clinic"))
    services = {
        s.name: s.duration_minutes
        for s in (
            await seeded.scalars(select(Service).where(Service.business_id == clinic.id))
        ).all()
    }
    assert services["Consultation"] == 20
    assert services["Follow-up"] == 15


async def test_the_salon_preset_has_stylists_and_its_own_services(
    seeded: AsyncSession,
) -> None:
    salon = await seeded.scalar(select(Business).where(Business.slug == "salon"))
    assert salon.kind == "salon"
    names = sorted(
        s.name
        for s in (
            await seeded.scalars(select(Service).where(Service.business_id == salon.id))
        ).all()
    )
    assert "Hair colour" in names
    assert "Consultation" not in names


async def test_every_business_uses_karachi_time(seeded: AsyncSession) -> None:
    businesses = (await seeded.scalars(select(Business))).all()
    assert {b.timezone for b in businesses} == {"Asia/Karachi"}


@pytest.mark.parametrize("slug", ["clinic", "salon"])
async def test_the_diary_is_not_empty(seeded: AsyncSession, slug: str) -> None:
    business = await seeded.scalar(select(Business).where(Business.slug == slug))
    bookings = (
        await seeded.scalars(select(Booking).where(Booking.business_id == business.id))
    ).all()
    assert len(bookings) > 50, "two weeks of diary should be substantial"


@pytest.mark.parametrize("slug", ["clinic", "salon"])
async def test_the_diary_spans_two_weeks_around_today(seeded: AsyncSession, slug: str) -> None:
    business = await seeded.scalar(select(Business).where(Business.slug == slug))
    bookings = (
        await seeded.scalars(select(Booking).where(Booking.business_id == business.id))
    ).all()
    days = {local_date(b.starts_at, KARACHI) for b in bookings}
    assert min(days) >= TODAY - dt.timedelta(days=7)
    assert max(days) <= TODAY + dt.timedelta(days=7)
    assert any(d > TODAY for d in days), "the demo needs upcoming bookings"
    assert any(d < TODAY for d in days), "and some history"


@pytest.mark.parametrize("slug", ["clinic", "salon"])
async def test_no_seeded_booking_falls_outside_opening_hours(
    seeded: AsyncSession, slug: str
) -> None:
    business = await seeded.scalar(select(Business).where(Business.slug == slug))
    schedule = await load_schedule(seeded, business)
    bookings = (
        await seeded.scalars(select(Booking).where(Booking.business_id == business.id))
    ).all()
    bad = [b for b in bookings if not within_opening_hours(schedule, b.starts_at, b.ends_at)]
    assert not bad, [
        (local_date(b.starts_at, KARACHI), local_time(b.starts_at, KARACHI)) for b in bad
    ]


async def test_no_clinic_booking_falls_in_the_jummah_break(
    seeded: AsyncSession,
) -> None:
    clinic = await seeded.scalar(select(Business).where(Business.slug == "clinic"))
    bookings = (await seeded.scalars(select(Booking).where(Booking.business_id == clinic.id))).all()
    break_start, break_end = CLINIC.jummah
    fridays = [b for b in bookings if local_date(b.starts_at, KARACHI).weekday() == 4]
    assert fridays, "the window should contain at least one Friday"
    for booking in fridays:
        start = local_time(booking.starts_at, KARACHI)
        end = local_time(booking.ends_at, KARACHI)
        assert not (start < break_end and end > break_start)


@pytest.mark.parametrize("slug", ["clinic", "salon"])
async def test_no_seeded_booking_overlaps_another(seeded: AsyncSession, slug: str) -> None:
    """The invariant the Postgres exclusion constraint also enforces.

    Checked here on SQLite too, because the seed must be correct by
    construction rather than only because the database would have stopped it.
    """
    business = await seeded.scalar(select(Business).where(Business.slug == slug))
    bookings = (
        await seeded.scalars(
            select(Booking)
            .where(Booking.business_id == business.id)
            .order_by(Booking.practitioner_id, Booking.starts_at)
        )
    ).all()
    by_person: dict[int, list[Booking]] = {}
    for booking in bookings:
        by_person.setdefault(booking.practitioner_id, []).append(booking)

    for person, rows in by_person.items():
        for earlier, later in zip(rows, rows[1:], strict=False):
            assert not overlaps(
                earlier.starts_at, earlier.ends_at, later.starts_at, later.ends_at
            ), f"practitioner {person}: {earlier.starts_at} overlaps {later.starts_at}"


@pytest.mark.parametrize("slug", ["clinic", "salon"])
async def test_no_seeded_booking_lands_on_a_holiday_or_a_closed_day(
    seeded: AsyncSession, slug: str
) -> None:
    business = await seeded.scalar(select(Business).where(Business.slug == slug))
    schedule = await load_schedule(seeded, business)
    spec = CLINIC if slug == "clinic" else SALON
    open_weekdays = set(spec.hours)

    bookings = (
        await seeded.scalars(select(Booking).where(Booking.business_id == business.id))
    ).all()
    for booking in bookings:
        day = local_date(booking.starts_at, KARACHI)
        assert not schedule.is_holiday(day), f"{slug} booked on holiday {day}"
        assert day.weekday() in open_weekdays, f"{slug} booked on a closed {day:%A}"


async def test_past_bookings_are_marked_completed(seeded: AsyncSession) -> None:
    bookings = (await seeded.scalars(select(Booking))).all()
    for booking in bookings:
        day = local_date(booking.starts_at, KARACHI)
        expected = "booked" if day >= TODAY else "completed"
        assert booking.status == expected


async def test_phone_numbers_are_obvious_placeholders(seeded: AsyncSession) -> None:
    """Nothing seeded may look like it could reach a real person."""
    from app.db.models import Customer

    customers = (await seeded.scalars(select(Customer))).all()
    assert customers
    for customer in customers:
        assert customer.phone.startswith("030000000"), customer.phone


async def test_phone_numbers_are_stored_as_canonical_digits(
    seeded: AsyncSession,
) -> None:
    """Stored as 11 digits so a lookup by number is an indexed equality test.

    `app.tools.resolve.format_phone` puts the space back for reading aloud.
    """
    from app.db.models import CallbackRequest, Customer
    from app.tools.resolve import format_phone, normalise_phone

    numbers = [c.phone for c in (await seeded.scalars(select(Customer))).all()]
    numbers += [c.phone for c in (await seeded.scalars(select(CallbackRequest))).all()]
    assert numbers
    for number in numbers:
        assert number.isdigit() and len(number) == 11, number
        assert normalise_phone(number) == number, "already canonical"
    assert format_phone(numbers[0]).count(" ") == 1


async def test_there_is_an_open_callback_for_the_staff_page(
    seeded: AsyncSession,
) -> None:
    callbacks = (
        await seeded.scalars(select(CallbackRequest).where(CallbackRequest.status == "open"))
    ).all()
    assert len(callbacks) == 1


async def test_seeding_twice_replaces_rather_than_duplicates(
    session: AsyncSession,
) -> None:
    await seed(session, today=TODAY)
    first = len((await session.scalars(select(Booking))).all())
    await seed(session, today=TODAY)
    second = len((await session.scalars(select(Booking))).all())
    assert first == second
    assert len((await session.scalars(select(Business))).all()) == 2


async def test_the_seed_is_deterministic(session: AsyncSession) -> None:
    await seed(session, today=TODAY)
    before = sorted(
        (b.practitioner_id, b.starts_at) for b in (await session.scalars(select(Booking))).all()
    )
    await seed(session, today=TODAY)
    after = sorted(
        (b.practitioner_id, b.starts_at) for b in (await session.scalars(select(Booking))).all()
    )
    assert before == after
