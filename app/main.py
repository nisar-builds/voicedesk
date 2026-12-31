"""FastAPI application.

The read-only endpoints below (`/health`, `/api/business`, `/api/slots`) are
what the staff page and a curl check read. The conversation itself lives in
`app.api.turns`, and the staff feed in `app.api.staff`.
"""

from __future__ import annotations

import datetime as dt
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import staff, turns
from app.api.deps import build_providers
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
from app.web import mount_frontend

log = logging.getLogger("voicedesk")

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class QuietHealthChecks(logging.Filter):
    """Keep the container's own health probe out of the access log.

    Compose probes /health every ten seconds. Left alone that is six lines a
    minute of nothing, and `docker compose logs` becomes useless for the thing
    people actually open it for: seeing whether their own request arrived.

    Filtered rather than silenced — a failing probe still shows up, because
    the container's health status changes and compose reports that.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        # uvicorn logs access lines with args
        # (client, method, path, http_version, status).
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            return args[2] != "/health"
        return True


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Build the providers once, and let go of the database on the way out.

    Constructing them here rather than per request keeps the HTTP connection
    pool warm — rebuilding a client every turn adds a handshake the caller
    waits through. None of them opens a connection or reads a key at startup,
    so the app still starts with no credentials configured.
    """
    settings = get_settings()
    # Added here rather than at import: uvicorn configures its loggers as it
    # starts, so a filter attached earlier would be thrown away.
    logging.getLogger("uvicorn.access").addFilter(QuietHealthChecks())
    application.state.providers = build_providers(settings)
    log.info(
        "providers ready — stt=%s llm=%s (%s) tts=%s",
        application.state.providers["stt"].name,
        application.state.providers["llm"].name,
        application.state.providers["llm"].model,
        application.state.providers["tts"].name,
    )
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

app.include_router(turns.router)
app.include_router(staff.router)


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
async def health(session: SessionDep) -> dict[str, str]:
    """Can this process actually do its job?

    It asks the database, which a health check that only proves the web server
    is listening does not. That weaker version reports healthy while every
    real request fails with a 500 — so a container stays in the load balancer,
    and `docker compose ps` says the stack is fine, after the database has
    gone away.
    """
    try:
        await session.execute(text("SELECT 1"))
    except (SQLAlchemyError, OSError) as exc:
        raise HTTPException(503, f"database unreachable: {exc.__class__.__name__}") from exc
    return {"status": "ok", "database": "ok"}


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


# ---------------------------------------------------------------------------
# The built frontend
#
# Registered last, deliberately: it ends in a catch-all route, and FastAPI
# matches in declaration order. Mounted before the API routers, every request
# would land here.
# ---------------------------------------------------------------------------

mount_frontend(app, Path(__file__).resolve().parent.parent / "web" / "dist")
