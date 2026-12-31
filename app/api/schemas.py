"""Request and response bodies.

Separate from the ORM on purpose: the browser never sees a database row. The
staff page in particular receives a view assembled for it, not a dump of
`bookings` joined to `customers`.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

__all__ = [
    "BookingOut",
    "CallbackOut",
    "ConversationOut",
    "ConversationSummary",
    "CostOut",
    "StaffOverview",
    "StartConversation",
    "TextTurnIn",
    "ToolCallOut",
    "TurnOut",
    "TurnReply",
]


class StartConversation(BaseModel):
    """Opening a call. Everything is optional: a caller starts anonymous."""

    business: str | None = Field(
        default=None, description="Slug of the business, e.g. 'clinic' or 'salon'."
    )
    language: str | None = Field(
        default=None, description="BCP-47 tag the browser recognised, e.g. 'en' or 'ur'."
    )


class ConversationOut(BaseModel):
    id: int
    business: str
    status: str
    language: str | None
    llm_provider: str
    model: str
    # So the page knows whether to speak the reply itself or play returned audio.
    tts_provider: str
    stt_accepts_audio: bool
    started_at: dt.datetime


class TextTurnIn(BaseModel):
    """The real path: the browser recognised the speech and posts the words."""

    conversation_id: int
    text: str = Field(min_length=1, max_length=2000)
    language: str | None = None


class ToolCallOut(BaseModel):
    tool: str
    decision: str
    ok: bool
    code: str
    booking_id: int | None = None


class CostOut(BaseModel):
    """What this turn cost and where the time went."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    usd: float
    stt_ms: int
    llm_ms: int
    tts_ms: int
    total_ms: int


class TurnReply(BaseModel):
    """What the browser gets back from a turn."""

    conversation_id: int
    caller_text: str
    reply_text: str
    # Base64 audio, only when a server-side TTS produced any. On the default
    # path this is null and the browser speaks `reply_text` itself.
    reply_audio_base64: str | None = None
    reply_audio_content_type: str | None = None
    spoken_by: str
    language: str | None = None
    awaiting_confirmation: bool
    tool_calls: list[ToolCallOut]
    cost: CostOut
    model: str
    # Set when the model refused, the provider failed, or the loop was cut off.
    degraded: str | None = None


# ---------------------------------------------------------------------------
# The staff page
# ---------------------------------------------------------------------------


class BookingOut(BaseModel):
    id: int
    starts_at: dt.datetime
    ends_at: dt.datetime
    when: str
    day: dt.date
    service: str
    practitioner: str
    customer_name: str
    phone: str
    status: str
    notes: str = ""


class CallbackOut(BaseModel):
    id: int
    customer_name: str
    phone: str
    reason: str
    status: str
    created_at: dt.datetime


class TurnOut(BaseModel):
    index: int
    role: str
    text: str
    total_ms: int | None = None
    cost_usd: float = 0.0


class ConversationSummary(BaseModel):
    id: int
    status: str
    customer_name: str
    phone: str | None
    language: str | None
    started_at: dt.datetime
    turns: list[TurnOut]
    awaiting_confirmation: bool
    cost_usd: float


class StaffOverview(BaseModel):
    """Everything the staff page needs on first load, in one request.

    The WebSocket then keeps it current. A page that reconnects re-fetches
    this rather than replaying a log it was never sent.
    """

    business: str
    today: dt.date
    now: str
    today_bookings: list[BookingOut]
    tomorrow_bookings: list[BookingOut]
    callbacks: list[CallbackOut]
    conversations: list[ConversationSummary]
    cost_usd_today: float
    turns_today: int
    average_total_ms: int | None
