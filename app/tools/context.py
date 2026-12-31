"""What every tool needs to do its job.

`now` is carried on the context rather than read from the clock inside each
tool, so a test can place the whole conversation at a fixed instant and every
rule — past bookings, lead time, "tomorrow" — resolves consistently across the
turns of that conversation.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.models import Business
from app.db.repository import get_business, load_schedule
from app.domain.slots import Schedule


@dataclass(slots=True)
class ToolContext:
    session: AsyncSession
    business: Business
    schedule: Schedule
    settings: Settings
    now: dt.datetime

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.business.timezone)

    @property
    def today(self) -> dt.date:
        return self.now.astimezone(self.tz).date()


async def build_context(
    session: AsyncSession,
    *,
    slug: str | None = None,
    now: dt.datetime | None = None,
    settings: Settings | None = None,
) -> ToolContext:
    """Load the business and its schedule once per turn."""
    settings = settings or get_settings()
    business = await get_business(session, slug or settings.business_slug)
    if business is None:
        raise LookupError(f"no seeded business '{slug or settings.business_slug}'")
    return ToolContext(
        session=session,
        business=business,
        schedule=await load_schedule(session, business),
        settings=settings,
        now=now or dt.datetime.now(dt.UTC),
    )
