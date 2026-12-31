"""What the staff see.

    GET /api/staff/overview   everything, once, on first load
    WS  /ws/staff             what has changed since

Two surfaces rather than one because they answer different questions. The
overview is the current state and can be re-fetched at any time; the socket is
a stream of things that happened and is not a log — a page that reconnects
fetches the overview again rather than replaying.

Read-only. Nothing here books, moves or cancels anything: staff act in the
clinic's own system, and this is a window onto a call in progress.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.api.deps import NowDep, SessionDep, SettingsDep, context_for
from app.api.schemas import (
    BookingOut,
    CallbackOut,
    ConversationSummary,
    StaffOverview,
    TurnOut,
)
from app.db.models import Booking, CallbackRequest, Conversation, Turn
from app.domain.timeutil import to_local
from app.realtime import hub
from app.tools.context import ToolContext

__all__ = ["router"]

log = logging.getLogger("voicedesk.staff")

router = APIRouter(tags=["staff"])

# How long a socket waits for an event before sending a keep-alive. Proxies
# and load balancers close a connection that has been quiet, and a staff page
# that silently stopped updating is worse than one that reconnects.
HEARTBEAT_SECONDS = 20

# A busy clinic's whole day is small; a runaway query is not. Both lists are
# bounded so one page load cannot read the entire bookings table.
MAX_BOOKINGS = 200
MAX_CALLBACKS = 50
MAX_CONVERSATIONS = 10
MAX_TURNS_PER_CONVERSATION = 40


@router.get("/api/staff/overview", response_model=StaffOverview)
async def overview(
    session: SessionDep,
    settings: SettingsDep,
    now: NowDep,
    business: str | None = None,
) -> StaffOverview:
    """Today, tomorrow, the callbacks, the live calls and what they cost."""
    ctx = await context_for(session, settings, now, slug=business)
    today = ctx.today
    tomorrow = today + dt.timedelta(days=1)

    return StaffOverview(
        business=ctx.business.name,
        today=today,
        now=ctx.now.astimezone(ctx.tz).isoformat(),
        today_bookings=await _bookings_on(ctx, today),
        tomorrow_bookings=await _bookings_on(ctx, tomorrow),
        callbacks=await _callbacks(ctx),
        conversations=await _conversations(ctx),
        **await _cost_today(ctx),
    )


@router.websocket("/ws/staff")
async def staff_feed(websocket: WebSocket) -> None:
    """The live feed.

    Send-only. Anything the page posts is ignored rather than acted on: this
    socket is unauthenticated in a portfolio demo, and a channel that can only
    push is one that cannot be used to do anything.
    """
    await websocket.accept()
    async with hub.subscribe() as queue:
        await websocket.send_json(
            {
                "event": "connected",
                "at": dt.datetime.now(dt.UTC).isoformat(),
                "data": {"subscribers": hub.subscriber_count},
            }
        )
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_SECONDS)
                except TimeoutError:
                    # Nothing happened. Say so, rather than let an idle
                    # connection be closed by something in the middle.
                    await websocket.send_json(
                        {"event": "ping", "at": dt.datetime.now(dt.UTC).isoformat(), "data": {}}
                    )
                    continue
                await websocket.send_json(event)
        except WebSocketDisconnect:
            log.info("staff page closed the socket")
        except RuntimeError as exc:  # pragma: no cover - transport teardown races
            log.info("staff socket ended: %s", exc)
        finally:
            with contextlib.suppress(RuntimeError):
                await websocket.close()


# ---------------------------------------------------------------------------
# The queries behind the overview
# ---------------------------------------------------------------------------


async def _bookings_on(ctx: ToolContext, day: dt.date) -> list[BookingOut]:
    """One local day's bookings.

    The window is built in the clinic's timezone and compared in UTC, which is
    how the rows are stored. Filtering on a stored date column would put a
    booking at 00:30 Karachi on the previous day.
    """
    start = dt.datetime.combine(day, dt.time.min, tzinfo=ctx.tz).astimezone(dt.UTC)
    end = start + dt.timedelta(days=1)

    rows = (
        await ctx.session.scalars(
            select(Booking)
            .where(
                Booking.business_id == ctx.business.id,
                Booking.status == "booked",
                Booking.starts_at >= start,
                Booking.starts_at < end,
            )
            .options(
                selectinload(Booking.customer),
                selectinload(Booking.service),
                selectinload(Booking.practitioner),
            )
            .order_by(Booking.starts_at)
            .limit(MAX_BOOKINGS)
        )
    ).all()

    return [
        BookingOut(
            id=b.id,
            starts_at=b.starts_at,
            ends_at=b.ends_at,
            when=to_local(b.starts_at, ctx.tz).strftime("%-I:%M %p").lower(),
            day=to_local(b.starts_at, ctx.tz).date(),
            service=b.service.name,
            practitioner=b.practitioner.name,
            customer_name=b.customer.name,
            phone=b.customer.phone,
            status=b.status,
            notes=b.notes or "",
        )
        for b in rows
    ]


async def _callbacks(ctx: ToolContext) -> list[CallbackOut]:
    rows = (
        await ctx.session.scalars(
            select(CallbackRequest)
            .where(
                CallbackRequest.business_id == ctx.business.id,
                CallbackRequest.status == "open",
            )
            .order_by(CallbackRequest.created_at.desc())
            .limit(MAX_CALLBACKS)
        )
    ).all()
    return [
        CallbackOut(
            id=c.id,
            customer_name=c.customer_name,
            phone=c.phone,
            reason=c.reason,
            status=c.status,
            created_at=c.created_at,
        )
        for c in rows
    ]


async def _conversations(ctx: ToolContext) -> list[ConversationSummary]:
    """The most recent calls, with their transcripts.

    Active calls first — those are the ones a member of staff might need to
    step into — then whatever ended most recently, so the page is not empty
    between calls during a demo.
    """
    rows = (
        await ctx.session.scalars(
            select(Conversation)
            .where(Conversation.business_id == ctx.business.id)
            .options(selectinload(Conversation.turns))
            .order_by(
                (Conversation.status != "active"),
                Conversation.started_at.desc(),
            )
            .limit(MAX_CONVERSATIONS)
        )
    ).all()

    summaries: list[ConversationSummary] = []
    for conversation in rows:
        turns = sorted(conversation.turns, key=lambda t: t.index)[-MAX_TURNS_PER_CONVERSATION:]
        summaries.append(
            ConversationSummary(
                id=conversation.id,
                status=conversation.status,
                customer_name=conversation.customer_name,
                phone=conversation.phone,
                language=conversation.language,
                started_at=conversation.started_at,
                awaiting_confirmation=conversation.pending_action is not None,
                cost_usd=float(sum(t.cost_usd or 0 for t in conversation.turns)),
                turns=[
                    TurnOut(
                        index=t.index,
                        role=t.role,
                        text=t.text,
                        total_ms=t.total_ms,
                        cost_usd=float(t.cost_usd or 0),
                    )
                    for t in turns
                ],
            )
        )
    return summaries


async def _cost_today(ctx: ToolContext) -> dict[str, object]:
    """What the assistant has cost since midnight, and how slow it has been.

    Aggregated in SQL rather than by loading the turns: the figure is a running
    total that a demo refreshes constantly, and it should not get slower as the
    day fills up.
    """
    midnight = dt.datetime.combine(ctx.today, dt.time.min, tzinfo=ctx.tz).astimezone(dt.UTC)
    row = (
        await ctx.session.execute(
            select(
                func.coalesce(func.sum(Turn.cost_usd), 0),
                func.count(Turn.id),
                func.avg(Turn.total_ms),
            )
            .join(Conversation, Turn.conversation_id == Conversation.id)
            .where(
                Conversation.business_id == ctx.business.id,
                Turn.role == "assistant",
                Turn.created_at >= midnight,
            )
        )
    ).one()

    total, count, average = row
    return {
        "cost_usd_today": float(total or 0),
        "turns_today": int(count or 0),
        "average_total_ms": int(average) if average is not None else None,
    }
