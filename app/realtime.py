"""The staff page's live feed.

An in-process publish/subscribe hub. Every turn, booking and callback is
published here and fanned out to whichever staff pages are connected.

Two deliberate limits, stated rather than hidden:

* **In-process.** One uvicorn worker holds the subscribers, so with several
  workers a staff page only sees events from the worker that served the turn.
  For one clinic on one process that is correct and costs nothing; the honest
  upgrade is Redis pub/sub, and the `Hub` interface is the seam to do it behind.
* **Fire and forget.** A page that connects mid-call does not get the history
  replayed — it fetches the current state once over HTTP and then follows
  along. Events are not a log.

The conversation loop knows nothing about any of this. The endpoint publishes
after a turn completes, from the `TurnOutcome` it already has, so the loop
stays testable without a socket anywhere near it.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any

__all__ = ["Hub", "conversation_lock", "hub"]

log = logging.getLogger("voicedesk.realtime")

# How many events a slow page may fall behind before it is dropped. A staff
# page that has stopped reading must not hold a turn up: the turn is the thing
# a caller is waiting on.
QUEUE_LIMIT = 64


class Hub:
    """Fans events out to the connected staff pages."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """One staff page's queue, removed again however the socket ends."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self._subscribers.add(queue)
        log.info("staff page connected (%d now)", len(self._subscribers))
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)
            log.info("staff page disconnected (%d left)", len(self._subscribers))

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        """Send an event to every connected page.

        Synchronous and non-blocking on purpose: publishing happens on the
        caller's request path, and a staff page must never be able to slow a
        phone call down. A page whose queue is full is dropped from this event
        rather than waited for.
        """
        if not self._subscribers:
            return
        message = {
            "event": event,
            "at": dt.datetime.now(dt.UTC).isoformat(),
            "data": payload,
        }
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                log.warning("dropping %s for a staff page that stopped reading", event)


hub = Hub()


# ---------------------------------------------------------------------------
# One turn at a time per conversation
# ---------------------------------------------------------------------------

_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


@contextlib.asynccontextmanager
async def conversation_lock(conversation_id: int) -> AsyncIterator[None]:
    """Serialise turns within one conversation.

    Two turns for the same call running at once would interleave appends to the
    wire history, and an edited history is exactly what the preserved-thinking
    check rejects. Worse, both could preview and both confirm. A caller cannot
    talk over themselves, but a retried request or a double-tapped button can,
    so the server does not rely on them not doing it.

    Per-process, like the hub, and for the same reason.
    """
    async with _locks[conversation_id]:
        yield
