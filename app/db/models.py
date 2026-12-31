"""VoiceDesk schema.

Times: every stored timestamp is UTC (``UtcDateTime``). Opening hours,
breaks and holidays are *local* wall-clock values for the business's own
timezone — a clinic opens at 09:00 Karachi time whatever UTC says — so they
are stored as naive ``Time``/``Date`` and combined with the timezone in
``app.domain.slots``.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    Time,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

BOOKING_STATUSES = ("booked", "cancelled", "completed")
CALLBACK_STATUSES = ("open", "done")


practitioner_services = Table(
    "practitioner_services",
    Base.metadata,
    Column(
        "practitioner_id",
        ForeignKey("practitioners.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("service_id", ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
)


class Business(Base):
    """One clinic or salon. The seed ships two: ``clinic`` and ``salon``."""

    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(32))  # "clinic" | "salon"
    address: Mapped[str] = mapped_column(String(255))
    phone: Mapped[str] = mapped_column(String(32))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Karachi")
    currency: Mapped[str] = mapped_column(String(8), default="PKR")

    practitioners: Mapped[list[Practitioner]] = relationship(
        back_populates="business", cascade="all, delete-orphan"
    )
    services: Mapped[list[Service]] = relationship(
        back_populates="business", cascade="all, delete-orphan"
    )
    opening_hours: Mapped[list[OpeningHours]] = relationship(
        back_populates="business", cascade="all, delete-orphan"
    )
    breaks: Mapped[list[RecurringBreak]] = relationship(
        back_populates="business", cascade="all, delete-orphan"
    )
    holidays: Mapped[list[Holiday]] = relationship(
        back_populates="business", cascade="all, delete-orphan"
    )


class Practitioner(Base):
    """A doctor or a stylist."""

    __tablename__ = "practitioners"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    title: Mapped[str] = mapped_column(String(64), default="")  # "Dr." | "Senior Stylist"
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    business: Mapped[Business] = relationship(back_populates="practitioners")
    services: Mapped[list[Service]] = relationship(
        secondary=practitioner_services, back_populates="practitioners"
    )
    bookings: Mapped[list[Booking]] = relationship(back_populates="practitioner")

    __table_args__ = (UniqueConstraint("business_id", "name", name="practitioner_name"),)


class Service(Base):
    """Something bookable, with a duration that drives slot length."""

    __tablename__ = "services"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    duration_minutes: Mapped[int] = mapped_column(Integer)
    price: Mapped[float] = mapped_column(Numeric(10, 2))
    description: Mapped[str] = mapped_column(Text, default="")
    # Other things a caller calls this: "check up", "jab", "colour". Data, not
    # code, because every business names its own services differently.
    # `app.tools.resolve.resolve_service` matches against these.
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)

    business: Mapped[Business] = relationship(back_populates="services")
    practitioners: Mapped[list[Practitioner]] = relationship(
        secondary=practitioner_services, back_populates="services"
    )
    bookings: Mapped[list[Booking]] = relationship(back_populates="service")

    __table_args__ = (
        UniqueConstraint("business_id", "name", name="service_name"),
        CheckConstraint("duration_minutes > 0", name="duration_positive"),
    )


class OpeningHours(Base):
    """One open window on one weekday, in the business's local wall clock.

    Several rows per weekday are allowed, which is how a split shift is
    expressed. ``weekday`` follows ``date.weekday()``: Monday is 0, Sunday 6.
    """

    __tablename__ = "opening_hours"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    weekday: Mapped[int] = mapped_column(Integer)
    opens_at: Mapped[dt.time] = mapped_column(Time)
    closes_at: Mapped[dt.time] = mapped_column(Time)

    business: Mapped[Business] = relationship(back_populates="opening_hours")

    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("opens_at < closes_at", name="window_ordered"),
        Index("ix_opening_hours_business_weekday", "business_id", "weekday"),
    )


class RecurringBreak(Base):
    """A weekly closure inside opening hours — the Friday Jummah prayer break.

    Kept separate from ``OpeningHours`` rather than expressed as two windows,
    so ``get_business_info()`` can name it when it tells a caller why the
    clinic is shut at 13:00 on a Friday.
    """

    __tablename__ = "recurring_breaks"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    weekday: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[dt.time] = mapped_column(Time)
    ends_at: Mapped[dt.time] = mapped_column(Time)
    reason: Mapped[str] = mapped_column(String(120))

    business: Mapped[Business] = relationship(back_populates="breaks")

    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("starts_at < ends_at", name="break_ordered"),
        Index("ix_recurring_breaks_business_weekday", "business_id", "weekday"),
    )


class Holiday(Base):
    """A whole local day with no bookable slots."""

    __tablename__ = "holidays"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[dt.date] = mapped_column(Date)
    name: Mapped[str] = mapped_column(String(120))

    business: Mapped[Business] = relationship(back_populates="holidays")

    __table_args__ = (UniqueConstraint("business_id", "day", name="holiday_day"),)


class Customer(Base):
    """A caller, identified by a (fake) phone number."""

    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())

    bookings: Mapped[list[Booking]] = relationship(back_populates="customer")

    __table_args__ = (UniqueConstraint("business_id", "phone", name="customer_phone"),)


class Booking(Base):
    """An appointment.

    ``starts_at`` / ``ends_at`` are UTC. ``ends_at`` is stored rather than
    derived from the service duration so that a service whose duration changes
    later does not silently move every historical appointment, and so the
    Postgres exclusion constraint has a column pair to build a range from.
    """

    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    practitioner_id: Mapped[int] = mapped_column(
        ForeignKey("practitioners.id", ondelete="RESTRICT"), index=True
    )
    service_id: Mapped[int] = mapped_column(
        ForeignKey("services.id", ondelete="RESTRICT"), index=True
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), index=True
    )
    starts_at: Mapped[dt.datetime]
    ends_at: Mapped[dt.datetime]
    status: Mapped[str] = mapped_column(String(16), default="booked", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    practitioner: Mapped[Practitioner] = relationship(back_populates="bookings")
    service: Mapped[Service] = relationship(back_populates="bookings")
    customer: Mapped[Customer] = relationship(back_populates="bookings")

    __table_args__ = (
        CheckConstraint("starts_at < ends_at", name="booking_ordered"),
        CheckConstraint("status IN ('booked', 'cancelled', 'completed')", name="status_known"),
        Index("ix_bookings_practitioner_window", "practitioner_id", "starts_at", "ends_at"),
    )


class CallbackRequest(Base):
    """Raised when the assistant cannot help and promises a human will call."""

    __tablename__ = "callback_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())

    __table_args__ = (CheckConstraint("status IN ('open', 'done')", name="status_known"),)


# --------------------------------------------------------------------------
# The conversation and its audit trail
# --------------------------------------------------------------------------

CONVERSATION_STATUSES = ("active", "ended")
TOOL_DECISIONS = ("executed", "previewed", "confirmed", "discarded", "refused")


class Conversation(Base):
    """One phone call.

    `wire_history` is the model-facing transcript — text, tool calls, tool
    results and reasoning blocks — stored so a call survives a restart.
    It is append-only: Claude Haiku 5.5 runs the preserved-thinking check,
    which rejects a history whose earlier turns were edited, so turns are
    added and never rewritten, summarised or re-ordered.

    It is also provider-specific. `llm_provider` and `model` record who wrote
    it; if either changes, the history is started afresh rather than replayed
    to a model that cannot read it.
    """

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    # Filled in once the caller identifies themselves, so staff can see who is
    # on the line before the booking exists.
    phone: Mapped[str | None] = mapped_column(String(32), default=None, index=True)
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    language: Mapped[str | None] = mapped_column(String(16), default=None)

    llm_provider: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(64), default="")
    wire_history: Mapped[list] = mapped_column(JSON, default=list)
    # The proposal read out and awaiting a yes; null when nothing is pending.
    pending_action: Mapped[dict | None] = mapped_column(JSON, default=None)

    started_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())
    ended_at: Mapped[dt.datetime | None] = mapped_column(default=None)

    turns: Mapped[list[Turn]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Turn.index",
    )
    tool_calls: Mapped[list[ToolCall]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="ToolCall.id"
    )

    __table_args__ = (CheckConstraint("status IN ('active', 'ended')", name="status_known"),)


class Turn(Base):
    """One thing said, by the caller or the assistant.

    The human-readable transcript, separate from `wire_history`: this is what
    the staff page shows and what survives a change of model. Latency and cost
    are recorded per assistant turn, which is what the cost panel reads.
    """

    __tablename__ = "turns"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    index: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text, default="")

    # Per-stage latency, so the demo can show where the time actually goes.
    stt_ms: Mapped[int | None] = mapped_column(default=None)
    llm_ms: Mapped[int | None] = mapped_column(default=None)
    tts_ms: Mapped[int | None] = mapped_column(default=None)
    total_ms: Mapped[int | None] = mapped_column(default=None)

    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # Priced from the table in config at the time of the call, so a later price
    # change does not silently rewrite what past calls cost.
    cost_usd: Mapped[float] = mapped_column(Numeric(12, 8), default=0)

    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())

    conversation: Mapped[Conversation] = relationship(back_populates="turns")

    __table_args__ = (
        UniqueConstraint("conversation_id", "index", name="turn_order"),
        CheckConstraint("role IN ('caller', 'assistant')", name="role_known"),
    )


class ToolCall(Base):
    """The audit log: every tool the model asked for, and what was decided.

    One row per request, whether it ran, was only previewed, or was refused —
    including the refusals, which are the interesting ones. A booking can be
    traced from the words that caused it to the row it wrote.
    """

    __tablename__ = "tool_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    turn_index: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(64), index=True)
    arguments: Mapped[dict] = mapped_column(JSON, default=dict)
    decision: Mapped[str] = mapped_column(String(16))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    code: Mapped[str] = mapped_column(String(32), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    booking_id: Mapped[int | None] = mapped_column(default=None)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(server_default=func.now())

    conversation: Mapped[Conversation] = relationship(back_populates="tool_calls")

    __table_args__ = (
        CheckConstraint(
            "decision IN ('executed', 'previewed', 'confirmed', 'discarded', 'refused')",
            name="decision_known",
        ),
    )


# --------------------------------------------------------------------------
# No double booking, layer 1 of 2: a database constraint.
#
# A GiST exclusion constraint makes two overlapping 'booked' rows for the same
# practitioner impossible, even under concurrency the application never sees.
# `btree_gist` supplies the `=` operator class for the integer column.
#
# SQLite has no equivalent, so this DDL is attached with `execute_if` and is a
# no-op there; unit tests exercise layer 2 (the transaction) instead, and
# `tests/test_double_booking_pg.py` covers this one against real Postgres.
#
# Alembic migration 0001 carries the same two statements. Keep them in step.
# --------------------------------------------------------------------------
BTREE_GIST_DDL = DDL("CREATE EXTENSION IF NOT EXISTS btree_gist")

NO_OVERLAP_DDL = DDL(
    """
    ALTER TABLE bookings ADD CONSTRAINT ck_bookings_no_double_booking
    EXCLUDE USING gist (
        practitioner_id WITH =,
        tstzrange(starts_at, ends_at) WITH &&
    ) WHERE (status = 'booked')
    """
)

event.listen(
    Base.metadata,
    "before_create",
    BTREE_GIST_DDL.execute_if(dialect="postgresql"),
)
event.listen(
    Booking.__table__,
    "after_create",
    NO_OVERLAP_DDL.execute_if(dialect="postgresql"),
)
