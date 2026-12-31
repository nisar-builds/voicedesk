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
from app.db.repository import get_business, get_business_by_id, load_schedule
from app.domain.slots import Schedule


@dataclass(slots=True)
class ToolContext:
    session: AsyncSession
    business: Business
    schedule: Schedule
    settings: Settings
    now: dt.datetime
    # When False a tool flushes instead of committing, so the caller decides
    # whether the work survives. The gateway uses this to run a write for real
    # inside a savepoint and roll it back — that is how a read-back can promise
    # exactly what confirming will do, without a second copy of the rules.
    autocommit: bool = True

    async def commit(self) -> None:
        """End the tool's work: durable, or only visible to this transaction."""
        if self.autocommit:
            await self.session.commit()
        else:
            await self.session.flush()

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
    business_id: int | None = None,
    now: dt.datetime | None = None,
    settings: Settings | None = None,
) -> ToolContext:
    """Load the business and its schedule once per turn.

    By `business_id` for a conversation already under way, by `slug` when one
    is starting. The id wins when both are given.
    """
    settings = settings or get_settings()
    if business_id is not None:
        business = await get_business_by_id(session, business_id)
        if business is None:
            raise LookupError(f"no business with id {business_id}")
    else:
        wanted = slug or settings.business_slug
        business = await get_business(session, wanted)
        if business is None:
            raise LookupError(f"no seeded business '{wanted}'")
    return ToolContext(
        session=session,
        business=business,
        schedule=await load_schedule(session, business),
        settings=settings,
        now=now or dt.datetime.now(dt.UTC),
    )
