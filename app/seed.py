"""Seed data: a fake clinic and a fake salon.

Everything here is invented. The phone numbers follow Pakistan's `03XX`
mobile shape but are reserved-looking placeholders (`0300 000000N`) so they
cannot reach a real person.

Existing bookings are laid down *through the slot engine* rather than at
hand-picked times. That way the seed can never produce an appointment outside
opening hours, inside the Jummah break or overlapping another — and if the
engine ever regresses, seeding fails loudly instead of writing bad rows.

Run with:  uv run python -m app.seed
"""

from __future__ import annotations

import asyncio
import datetime as dt
import random
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db.models import (
    Booking,
    Business,
    CallbackRequest,
    Customer,
    Holiday,
    OpeningHours,
    Practitioner,
    RecurringBreak,
    Service,
    practitioner_services,
)
from app.db.repository import build_schedule
from app.db.session import dispose_engine, get_sessionmaker
from app.domain.slots import Busy, free_slots

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)

# Deterministic: the same `today` always yields the same bookings.
BOOKING_SEED = 20260101

# How much of the diary is already full, per business.
OCCUPANCY = 0.45

# Existing bookings span one week back and one week forward from today.
HISTORY_DAYS = 7
FUTURE_DAYS = 7


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    duration_minutes: int
    price: float
    description: str
    # Indexes into the business's practitioner list; empty means everyone.
    practitioners: tuple[int, ...] = ()
    # What callers actually say. Matched by `app.tools.resolve.resolve_service`.
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class PractitionerSpec:
    name: str
    title: str


@dataclass(frozen=True)
class BusinessSpec:
    slug: str
    kind: str
    name: str
    address: str
    phone: str
    currency: str
    practitioners: tuple[PractitionerSpec, ...]
    services: tuple[ServiceSpec, ...]
    # weekday -> (opens, closes); a weekday absent from the mapping is closed.
    hours: dict[int, tuple[dt.time, tuple[int, int]]]
    jummah: tuple[dt.time, dt.time]


def _t(hour: int, minute: int = 0) -> dt.time:
    return dt.time(hour, minute)


CLINIC = BusinessSpec(
    slug="clinic",
    kind="clinic",
    name="Shifa Family Clinic",
    address="12-C, Khayaban-e-Bukhari, Phase VI, DHA, Karachi",
    phone="021 3500 0000",
    currency="PKR",
    practitioners=(
        PractitionerSpec("Ayesha Siddiqui", "Dr."),
        PractitionerSpec("Bilal Ahmed", "Dr."),
        PractitionerSpec("Nadia Khan", "Dr."),
    ),
    services=(
        ServiceSpec(
            "Consultation",
            20,
            2500,
            "A new complaint, seen by a GP.",
            aliases=("consult", "consultancy", "doctor visit", "opd", "new problem"),
        ),
        ServiceSpec(
            "Follow-up",
            15,
            1500,
            "A review after an earlier visit.",
            aliases=("follow up", "followup", "review", "revisit", "report dikhana"),
        ),
        ServiceSpec(
            "Vaccination",
            10,
            1200,
            "Routine childhood or travel vaccines.",
            practitioners=(2,),
            aliases=("vaccine", "jab", "shot", "immunisation", "immunization", "teeka"),
        ),
        ServiceSpec(
            "Health check",
            40,
            6000,
            "A full check with basic bloodwork.",
            aliases=("checkup", "check up", "full check", "annual check", "medical"),
        ),
    ),
    hours={
        MON: (_t(9), (19, 0)),
        TUE: (_t(9), (19, 0)),
        WED: (_t(9), (19, 0)),
        THU: (_t(9), (19, 0)),
        FRI: (_t(9), (19, 0)),
        SAT: (_t(10), (16, 0)),
        # Sunday closed.
    },
    jummah=(_t(12, 45), _t(14, 15)),
)

SALON = BusinessSpec(
    slug="salon",
    kind="salon",
    name="Gloss & Co Salon",
    address="Shop 4, Zamzama Boulevard, Phase V, DHA, Karachi",
    phone="021 3580 0000",
    currency="PKR",
    practitioners=(
        PractitionerSpec("Hina Raza", "Senior Stylist"),
        PractitionerSpec("Sana Malik", "Stylist"),
        PractitionerSpec("Farah Jamil", "Colour Specialist"),
    ),
    services=(
        ServiceSpec("Haircut", 30, 3500, "Cut and finish.", aliases=("hair cut", "cut", "trim")),
        ServiceSpec(
            "Blow dry",
            25,
            2500,
            "Wash and blow dry.",
            aliases=("blowdry", "blow-dry", "wash and blow dry", "styling"),
        ),
        ServiceSpec(
            "Hair colour",
            90,
            12000,
            "Full colour or roots.",
            practitioners=(0, 2),
            aliases=("hair color", "colour", "color", "dye", "highlights", "roots"),
        ),
        ServiceSpec(
            "Manicure", 40, 3000, "File, shape and polish.", aliases=("nails", "nail", "mani")
        ),
        ServiceSpec(
            "Bridal trial",
            120,
            25000,
            "Hair and makeup trial.",
            practitioners=(0,),
            aliases=("bridal", "bride", "wedding trial", "dulhan"),
        ),
    ),
    hours={
        TUE: (_t(11), (20, 0)),
        WED: (_t(11), (20, 0)),
        THU: (_t(11), (20, 0)),
        FRI: (_t(11), (20, 0)),
        SAT: (_t(10), (21, 0)),
        SUN: (_t(12), (18, 0)),
        # Monday closed.
    },
    jummah=(_t(12, 45), _t(14, 15)),
)

# Fake customers. Names are common in Karachi; the numbers follow Pakistan's
# `03XX` mobile shape but are placeholders that cannot reach anyone.
#
# Stored as canonical 11 digits (`03000000001`) so a lookup by phone is an
# indexed equality test; `app.tools.resolve.format_phone` adds the space back
# for reading aloud and for the UI.
CUSTOMERS = (
    ("Ali Raza", "03000000001"),
    ("Fatima Sheikh", "03000000002"),
    ("Usman Tariq", "03000000003"),
    ("Zainab Qureshi", "03000000004"),
    ("Hassan Javed", "03000000005"),
    ("Mariam Butt", "03000000006"),
    ("Imran Shah", "03000000007"),
    ("Sadia Noor", "03000000008"),
    ("Kamran Alvi", "03000000009"),
    ("Rabia Aslam", "03000000010"),
    ("Omar Farooq", "03000000011"),
    ("Hira Mansoor", "03000000012"),
)


def _holidays(today: dt.date) -> list[tuple[dt.date, str]]:
    """A few fixed public holidays in the seeded window.

    Pakistan's Kashmir Day (5 Feb), Pakistan Day (23 Mar), Labour Day (1 May)
    and Independence Day (14 Aug), for this year and next so the two-week
    window always has a chance of hitting one.
    """
    out: list[tuple[dt.date, str]] = []
    for year in (today.year, today.year + 1):
        out.extend(
            [
                (dt.date(year, 2, 5), "Kashmir Day"),
                (dt.date(year, 3, 23), "Pakistan Day"),
                (dt.date(year, 5, 1), "Labour Day"),
                (dt.date(year, 8, 14), "Independence Day"),
                (dt.date(year, 12, 25), "Quaid-e-Azam Day"),
            ]
        )
    return out


async def _clear(session: AsyncSession) -> None:
    """Remove everything, children first.

    `practitioner_services` is deleted explicitly: it has no ORM class for a
    relationship cascade to act through, and SQLite ignores ``ON DELETE
    CASCADE`` unless ``PRAGMA foreign_keys`` is on, so leaving it to the
    database would strand its rows and break the next seed.
    """
    await session.execute(delete(practitioner_services))
    for table in (
        Booking,
        CallbackRequest,
        Customer,
        Holiday,
        RecurringBreak,
        OpeningHours,
        Service,
        Practitioner,
        Business,
    ):
        await session.execute(delete(table))
    await session.flush()
    # Drop the wiped rows from the identity map so a re-seed in the same
    # session starts clean.
    session.expunge_all()


async def _create_business(
    session: AsyncSession, spec: BusinessSpec, today: dt.date, tz: ZoneInfo
) -> Business:
    business = Business(
        slug=spec.slug,
        kind=spec.kind,
        name=spec.name,
        address=spec.address,
        phone=spec.phone,
        timezone=str(tz),
        currency=spec.currency,
    )
    session.add(business)
    await session.flush()

    people = [
        Practitioner(business_id=business.id, name=p.name, title=p.title, active=True)
        for p in spec.practitioners
    ]
    session.add_all(people)
    await session.flush()

    for svc in spec.services:
        service = Service(
            business_id=business.id,
            name=svc.name,
            duration_minutes=svc.duration_minutes,
            price=svc.price,
            description=svc.description,
            aliases=list(svc.aliases),
        )
        chosen = svc.practitioners or tuple(range(len(people)))
        service.practitioners = [people[i] for i in chosen]
        session.add(service)

    for weekday, (opens, (close_h, close_m)) in spec.hours.items():
        session.add(
            OpeningHours(
                business_id=business.id,
                weekday=weekday,
                opens_at=opens,
                closes_at=dt.time(close_h, close_m),
            )
        )

    if FRI in spec.hours:
        session.add(
            RecurringBreak(
                business_id=business.id,
                weekday=FRI,
                starts_at=spec.jummah[0],
                ends_at=spec.jummah[1],
                reason="Jummah prayer",
            )
        )

    for day, name in _holidays(today):
        session.add(Holiday(business_id=business.id, day=day, name=name))

    await session.flush()
    return business


async def _create_customers(session: AsyncSession, business: Business) -> list[Customer]:
    people = [
        Customer(business_id=business.id, name=name, phone=phone) for name, phone in CUSTOMERS
    ]
    session.add_all(people)
    await session.flush()
    return people


async def _fill_diary(
    session: AsyncSession,
    business: Business,
    customers: list[Customer],
    today: dt.date,
    tz: ZoneInfo,
    rng: random.Random,
) -> int:
    """Book a share of the real free slots across the seeded window."""
    hours = list(
        await session.scalars(select(OpeningHours).where(OpeningHours.business_id == business.id))
    )
    breaks = list(
        await session.scalars(
            select(RecurringBreak).where(RecurringBreak.business_id == business.id)
        )
    )
    holidays = list(
        await session.scalars(select(Holiday).where(Holiday.business_id == business.id))
    )
    schedule = build_schedule(tz=tz, hours=hours, breaks=breaks, holidays=holidays)

    # Ordered by name, not by id: a re-seed assigns fresh ids, and `rng.sample`
    # permutes positions, so an unordered query would make the "deterministic"
    # seed produce a different diary on every run.
    services = list(
        await session.scalars(
            select(Service)
            .options(selectinload(Service.practitioners))
            .where(Service.business_id == business.id)
            .order_by(Service.name)
        )
    )

    # Everything in the window is bookable, past included, so `now` is pushed
    # behind the start of the window.
    window_start = today - dt.timedelta(days=HISTORY_DAYS)
    far_past = dt.datetime.combine(window_start - dt.timedelta(days=1), dt.time(0), tzinfo=dt.UTC)

    taken: list[Busy] = []
    created = 0

    for offset in range(HISTORY_DAYS + FUTURE_DAYS + 1):
        day = window_start + dt.timedelta(days=offset)
        for service in rng.sample(services, k=len(services)):
            # Sorted by name for the same reason as the query above.
            people = [p.id for p in sorted(service.practitioners, key=lambda p: p.name) if p.active]
            if not people:
                continue
            candidates = free_slots(
                schedule=schedule,
                day=day,
                duration_minutes=service.duration_minutes,
                practitioner_ids=people,
                busy=taken,
                now=far_past,
            )
            if not candidates:
                continue
            take = max(1, int(len(candidates) * OCCUPANCY / len(services)))
            for slot in rng.sample(candidates, k=min(take, len(candidates))):
                # `free_slots` was given the bookings made so far, but two
                # services picked in the same pass can still collide, so
                # re-check against what has actually been taken.
                practitioner_id = next(
                    (
                        pid
                        for pid in slot.practitioner_ids
                        if not any(
                            b.practitioner_id == pid and b.start < slot.end and slot.start < b.end
                            for b in taken
                        )
                    ),
                    None,
                )
                if practitioner_id is None:
                    continue
                customer = rng.choice(customers)
                session.add(
                    Booking(
                        business_id=business.id,
                        practitioner_id=practitioner_id,
                        service_id=service.id,
                        customer_id=customer.id,
                        starts_at=slot.start,
                        ends_at=slot.end,
                        status="booked" if day >= today else "completed",
                    )
                )
                taken.append(
                    Busy(
                        practitioner_id=practitioner_id,
                        start=slot.start,
                        end=slot.end,
                    )
                )
                created += 1

    await session.flush()
    return created


async def seed(session: AsyncSession, *, today: dt.date | None = None) -> dict[str, int]:
    """Wipe and re-seed both businesses. Returns a per-business booking count."""
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    today = today or dt.datetime.now(tz).date()

    await _clear(session)

    counts: dict[str, int] = {}
    for spec in (CLINIC, SALON):
        business = await _create_business(session, spec, today, tz)
        customers = await _create_customers(session, business)
        rng = random.Random(f"{BOOKING_SEED}-{spec.slug}")
        counts[spec.slug] = await _fill_diary(session, business, customers, today, tz, rng)

    # One open callback request so the staff page has something to show.
    clinic = await session.scalar(select(Business).where(Business.slug == "clinic"))
    assert clinic is not None
    session.add(
        CallbackRequest(
            business_id=clinic.id,
            customer_name="Sadia Noor",
            phone="03000000008",
            reason="Asked whether the clinic takes her insurance plan.",
        )
    )

    await session.commit()
    return counts


async def main() -> None:
    async with get_sessionmaker()() as session:
        counts = await seed(session)
    for slug, count in counts.items():
        print(f"seeded {slug}: {count} bookings")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
