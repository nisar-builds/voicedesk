"""FastAPI application.

Phase 1 exposes only enough to prove the stack is wired: health, the seeded
business, and a read-only slot search. The conversation endpoints
(`/text/turn`, `/voice/turn`) and the staff WebSocket arrive in Phase 4.
"""

from __future__ import annotations

import datetime as dt
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.repository import (
    busy_between,
    get_business,
    load_schedule,
    practitioners_for_service,
    service_by_name,
)
from app.db.session import dispose_engine, get_session
from app.domain.slots import free_slots
from app.domain.timeutil import format_local, to_utc

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await dispose_engine()


app = FastAPI(
    title="VoiceDesk",
    version="0.1.0",
    summary="Voice appointment assistant for clinics and salons.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ServiceOut(BaseModel):
    name: str
    duration_minutes: int
    price: float
    description: str


class PractitionerOut(BaseModel):
    id: int
    name: str
    title: str


class OpeningHoursOut(BaseModel):
    weekday: int
    opens_at: dt.time
    closes_at: dt.time


class BreakOut(BaseModel):
    weekday: int
    starts_at: dt.time
    ends_at: dt.time
    reason: str


class BusinessOut(BaseModel):
    slug: str
    kind: str
    name: str
    address: str
    phone: str
    timezone: str
    currency: str
    today: dt.date
    services: list[ServiceOut]
    practitioners: list[PractitionerOut]
    opening_hours: list[OpeningHoursOut]
    breaks: list[BreakOut]
    holidays: list[dt.date]


class SlotOut(BaseModel):
    start: dt.datetime
    end: dt.datetime
    local: str
    practitioner_ids: list[int]


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/business", response_model=BusinessOut)
async def read_business(session: SessionDep, settings: SettingsDep) -> BusinessOut:
    """Hours, address and prices — the data behind `get_business_info()`."""
    business = await get_business(session, settings.business_slug)
    if business is None:
        raise HTTPException(404, f"no seeded business '{settings.business_slug}'")

    await session.refresh(
        business, ["services", "practitioners", "opening_hours", "breaks", "holidays"]
    )
    return BusinessOut(
        slug=business.slug,
        kind=business.kind,
        name=business.name,
        address=business.address,
        phone=business.phone,
        timezone=business.timezone,
        currency=business.currency,
        today=dt.datetime.now(settings.tz).date(),
        services=[
            ServiceOut(
                name=s.name,
                duration_minutes=s.duration_minutes,
                price=float(s.price),
                description=s.description,
            )
            for s in sorted(business.services, key=lambda s: s.name)
        ],
        practitioners=[
            PractitionerOut(id=p.id, name=p.name, title=p.title)
            for p in sorted(business.practitioners, key=lambda p: p.name)
            if p.active
        ],
        opening_hours=[
            OpeningHoursOut(weekday=h.weekday, opens_at=h.opens_at, closes_at=h.closes_at)
            for h in sorted(business.opening_hours, key=lambda h: (h.weekday, h.opens_at))
        ],
        breaks=[
            BreakOut(
                weekday=b.weekday,
                starts_at=b.starts_at,
                ends_at=b.ends_at,
                reason=b.reason,
            )
            for b in business.breaks
        ],
        holidays=sorted(h.day for h in business.holidays),
    )


@app.get("/api/slots", response_model=list[SlotOut])
async def read_slots(
    session: SessionDep,
    settings: SettingsDep,
    service: Annotated[str, Query(description="Service name, e.g. Consultation")],
    day: Annotated[dt.date, Query(description="Local calendar day, YYYY-MM-DD")],
    practitioner: Annotated[str | None, Query()] = None,
    from_time: Annotated[dt.time | None, Query()] = None,
    to_time: Annotated[dt.time | None, Query()] = None,
) -> list[SlotOut]:
    """Free slots on one local day — the data behind `check_slots()`."""
    business = await get_business(session, settings.business_slug)
    if business is None:
        raise HTTPException(404, f"no seeded business '{settings.business_slug}'")

    found = await service_by_name(session, business, service)
    if found is None:
        raise HTTPException(404, f"no service called '{service}'")

    people = await practitioners_for_service(session, found, practitioner)
    if not people:
        return []

    tz = settings.tz
    day_start = to_utc(day, dt.time(0), tz)
    day_end = day_start + dt.timedelta(days=1)
    ids = [p.id for p in people]

    slots = free_slots(
        schedule=await load_schedule(session, business),
        day=day,
        duration_minutes=found.duration_minutes,
        practitioner_ids=ids,
        busy=await busy_between(session, business, day_start, day_end, ids),
        now=dt.datetime.now(dt.UTC),
        granularity_minutes=settings.slot_granularity_minutes,
        lead_minutes=settings.booking_lead_minutes,
        time_range=(from_time, to_time) if from_time and to_time else None,
    )
    return [
        SlotOut(
            start=s.start,
            end=s.end,
            local=format_local(s.start, tz),
            practitioner_ids=list(s.practitioner_ids),
        )
        for s in slots
    ]
