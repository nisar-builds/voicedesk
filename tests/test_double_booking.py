"""No double booking, layer 1: the database constraint itself.

The GiST exclusion constraint on `bookings` is the backstop that holds even
when two requests interleave inside the window between "is this slot free?"
and "insert". Layer 2 — the transaction in `book_appointment` — arrives with
the tool functions in Phase 2.

Only PostgreSQL can express this constraint, so these tests are marked
`postgres` and skipped by default:

    uv run pytest -m postgres

The last test in the file runs on SQLite and pins down what is *not* protected
there, so the gap is recorded rather than assumed.
"""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Booking, Business, Customer, Practitioner, Service
from tests.factories import karachi

pytestmark = pytest.mark.asyncio

START = karachi(2027, 1, 6, 10, 0)
END = karachi(2027, 1, 6, 10, 20)


async def _minimal_business(session: AsyncSession) -> tuple[int, list[int], int, int]:
    """One business, two practitioners, one service, one customer."""
    business = Business(
        slug="clinic",
        kind="clinic",
        name="Test Clinic",
        address="Karachi",
        phone="021 3500 0000",
        timezone="Asia/Karachi",
        currency="PKR",
    )
    session.add(business)
    await session.flush()

    people = [
        Practitioner(business_id=business.id, name="Dr. A", title="Dr."),
        Practitioner(business_id=business.id, name="Dr. B", title="Dr."),
    ]
    session.add_all(people)
    service = Service(business_id=business.id, name="Consultation", duration_minutes=20, price=2500)
    customer = Customer(business_id=business.id, name="Ali Raza", phone="0300 0000001")
    session.add_all([service, customer])
    await session.flush()
    return business.id, [p.id for p in people], service.id, customer.id


def _booking(
    ids: tuple[int, list[int], int, int],
    *,
    start: dt.datetime,
    end: dt.datetime,
    practitioner: int = 0,
    status: str = "booked",
) -> Booking:
    business_id, people, service_id, customer_id = ids
    return Booking(
        business_id=business_id,
        practitioner_id=people[practitioner],
        service_id=service_id,
        customer_id=customer_id,
        starts_at=start,
        ends_at=end,
        status=status,
    )


# ---------------------------------------------------------------------------
# PostgreSQL: the real constraint
# ---------------------------------------------------------------------------


@pytest.mark.postgres
async def test_the_constraint_exists(pg_session: AsyncSession) -> None:
    """Fail loudly if the dialect-guarded DDL ever stops running.

    `contype = 'x'` is PostgreSQL's code for an exclusion constraint; they are
    not reported by SQLAlchemy's check-constraint inspection, so the catalogue
    is queried directly.
    """
    definition = await pg_session.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = :name AND contype = 'x'"
        ),
        {"name": "ck_bookings_no_double_booking"},
    )
    assert definition is not None, "exclusion constraint is missing from bookings"
    assert "tstzrange(starts_at, ends_at)" in definition
    assert "status" in definition  # the partial WHERE that exempts cancellations


@pytest.mark.postgres
async def test_an_overlapping_booking_is_refused(pg_session: AsyncSession) -> None:
    ids = await _minimal_business(pg_session)
    pg_session.add(_booking(ids, start=START, end=END))
    await pg_session.flush()

    # Starts one minute before the first ends.
    pg_session.add(
        _booking(ids, start=END - dt.timedelta(minutes=1), end=END + dt.timedelta(minutes=19))
    )
    with pytest.raises(IntegrityError) as excinfo:
        await pg_session.flush()
    assert "ck_bookings_no_double_booking" in str(excinfo.value)


@pytest.mark.postgres
async def test_an_identical_booking_is_refused(pg_session: AsyncSession) -> None:
    ids = await _minimal_business(pg_session)
    pg_session.add(_booking(ids, start=START, end=END))
    await pg_session.flush()
    pg_session.add(_booking(ids, start=START, end=END))
    with pytest.raises(IntegrityError):
        await pg_session.flush()


@pytest.mark.postgres
async def test_back_to_back_bookings_are_allowed(pg_session: AsyncSession) -> None:
    """`tstzrange` is half-open, so 10:00-10:20 and 10:20-10:40 do not clash.

    This must agree with `app.domain.slots.overlaps`; if the two ever drift,
    the engine will offer a slot the database then rejects.
    """
    ids = await _minimal_business(pg_session)
    pg_session.add(_booking(ids, start=START, end=END))
    pg_session.add(_booking(ids, start=END, end=END + dt.timedelta(minutes=20)))
    await pg_session.flush()
    assert await pg_session.scalar(select(Booking).where(Booking.starts_at == END))


@pytest.mark.postgres
async def test_a_second_practitioner_may_take_the_same_time(
    pg_session: AsyncSession,
) -> None:
    ids = await _minimal_business(pg_session)
    pg_session.add(_booking(ids, start=START, end=END, practitioner=0))
    pg_session.add(_booking(ids, start=START, end=END, practitioner=1))
    await pg_session.flush()
    count = len((await pg_session.scalars(select(Booking))).all())
    assert count == 2


@pytest.mark.postgres
async def test_a_cancelled_booking_frees_its_slot(pg_session: AsyncSession) -> None:
    """The constraint's WHERE clause exempts non-'booked' rows, so cancelling
    and rebooking the same time is allowed — and the cancelled row stays for
    the audit trail rather than being deleted."""
    ids = await _minimal_business(pg_session)
    first = _booking(ids, start=START, end=END, status="cancelled")
    pg_session.add(first)
    await pg_session.flush()
    pg_session.add(_booking(ids, start=START, end=END, status="booked"))
    await pg_session.flush()
    rows = (await pg_session.scalars(select(Booking))).all()
    assert sorted(b.status for b in rows) == ["booked", "cancelled"]


@pytest.mark.postgres
async def test_cancelling_then_reinstating_a_clash_is_refused(
    pg_session: AsyncSession,
) -> None:
    """Flipping a cancelled row back to 'booked' over a live one is caught too —
    the constraint covers UPDATE, not only INSERT."""
    ids = await _minimal_business(pg_session)
    cancelled = _booking(ids, start=START, end=END, status="cancelled")
    pg_session.add(cancelled)
    pg_session.add(_booking(ids, start=START, end=END, status="booked"))
    await pg_session.flush()

    cancelled.status = "booked"
    with pytest.raises(IntegrityError):
        await pg_session.flush()


# ---------------------------------------------------------------------------
# SQLite: what the unit-test backend does *not* protect
# ---------------------------------------------------------------------------


async def test_sqlite_has_no_exclusion_constraint(session: AsyncSession) -> None:
    """SQLite accepts an overlap the database would otherwise refuse.

    Recorded deliberately: it is why the tests above are marked `postgres`,
    and why `book_appointment` must carry its own transactional check rather
    than leaning on the constraint alone.
    """
    ids = await _minimal_business(session)
    session.add(_booking(ids, start=START, end=END))
    session.add(_booking(ids, start=START, end=END))
    await session.flush()  # no IntegrityError here
    assert len((await session.scalars(select(Booking))).all()) == 2
