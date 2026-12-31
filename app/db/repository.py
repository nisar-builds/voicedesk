"""Reads that turn ORM rows into the plain dataclasses the domain works with."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Booking,
    Business,
    Holiday,
    OpeningHours,
    Practitioner,
    RecurringBreak,
    Service,
)
from app.domain.slots import Busy, OpenWindow, RecurringBreakWindow, Schedule


def _business_query():
    """The eager loads every caller of a Business needs.

    Shared so that loading by slug and loading by id cannot drift apart: a
    missing `selectinload` here surfaces as MissingGreenlet deep inside the
    prompt builder, a long way from the cause.
    """
    return select(Business).options(
        selectinload(Business.services),
        selectinload(Business.practitioners),
        selectinload(Business.opening_hours),
        selectinload(Business.breaks),
        selectinload(Business.holidays),
    )


async def get_business_by_id(session: AsyncSession, business_id: int) -> Business | None:
    """Resolve a live conversation's own business.

    By id, not by a slug the client sent: a caller must not be able to move a
    call in progress to another business by editing a query parameter.
    """
    return await session.scalar(_business_query().where(Business.id == business_id))


async def get_business(session: AsyncSession, slug: str) -> Business | None:
    """The business, with everything the system prompt and the tools will read.

    Loaded eagerly in one go rather than lazily on demand: under asyncio a lazy
    relationship read raises MissingGreenlet instead of quietly issuing a
    query, and `build_system_prompt` is deliberately synchronous — it walks
    hours, services and staff to build a string, and should not be an async
    function because of how its data happens to arrive.
    """
    return await session.scalar(_business_query().where(Business.slug == slug))


async def load_schedule(session: AsyncSession, business: Business) -> Schedule:
    """Opening hours, breaks and holidays for one business."""
    hours = (
        await session.scalars(select(OpeningHours).where(OpeningHours.business_id == business.id))
    ).all()
    breaks = (
        await session.scalars(
            select(RecurringBreak).where(RecurringBreak.business_id == business.id)
        )
    ).all()
    holidays = (
        await session.scalars(select(Holiday).where(Holiday.business_id == business.id))
    ).all()
    return build_schedule(
        tz=ZoneInfo(business.timezone), hours=hours, breaks=breaks, holidays=holidays
    )


def build_schedule(
    *,
    tz: ZoneInfo,
    hours: list[OpeningHours],
    breaks: list[RecurringBreak],
    holidays: list[Holiday],
) -> Schedule:
    """Assemble a `Schedule` from already-loaded rows."""
    return Schedule(
        tz=tz,
        opening_hours=tuple(
            OpenWindow(weekday=h.weekday, opens_at=h.opens_at, closes_at=h.closes_at) for h in hours
        ),
        breaks=tuple(
            RecurringBreakWindow(
                weekday=b.weekday,
                starts_at=b.starts_at,
                ends_at=b.ends_at,
                reason=b.reason,
            )
            for b in breaks
        ),
        holidays=frozenset(h.day for h in holidays),
    )


async def service_by_name(session: AsyncSession, business: Business, name: str) -> Service | None:
    """Case-insensitive service lookup, with practitioners eagerly loaded."""
    return await session.scalar(
        select(Service)
        .options(selectinload(Service.practitioners))
        .where(Service.business_id == business.id)
        .where(Service.name.ilike(name))
    )


async def practitioners_for_service(
    session: AsyncSession, service: Service, preferred_name: str | None = None
) -> list[Practitioner]:
    """Active practitioners who offer `service`.

    When `preferred_name` matches one of them, they are returned first so a
    caller's stated preference survives into the offered slots.
    """
    people = [p for p in service.practitioners if p.active]
    people.sort(key=lambda p: p.name)
    if preferred_name:
        needle = preferred_name.strip().casefold()
        people.sort(key=lambda p: needle not in p.name.casefold())
    return people


async def busy_between(
    session: AsyncSession,
    business: Business,
    start: dt.datetime,
    end: dt.datetime,
    practitioner_ids: list[int] | None = None,
    exclude_booking_id: int | None = None,
) -> list[Busy]:
    """Live ('booked') appointments overlapping the half-open window.

    `exclude_booking_id` leaves one appointment out. Rescheduling needs that:
    moving a 20-minute appointment by 10 minutes would otherwise be refused as
    a clash with the very appointment being moved.
    """
    query = (
        select(Booking)
        .where(Booking.business_id == business.id)
        .where(Booking.status == "booked")
        .where(Booking.starts_at < end)
        .where(Booking.ends_at > start)
    )
    if practitioner_ids is not None:
        query = query.where(Booking.practitioner_id.in_(practitioner_ids))
    if exclude_booking_id is not None:
        query = query.where(Booking.id != exclude_booking_id)
    rows = (await session.scalars(query)).all()
    return [Busy(practitioner_id=b.practitioner_id, start=b.starts_at, end=b.ends_at) for b in rows]
