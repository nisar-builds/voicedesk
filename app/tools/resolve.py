"""Matching what a caller said to a row in the database.

Speech does not arrive as `Consultation`. It arrives as "a consultation
please", "check up", "the jab", "colour". Resolving that is done here, in
Python, against each business's own alias list — not handed to the model —
so the tool contract stays strict and a mis-hearing fails loudly with the
list of real services instead of silently booking the wrong thing.
"""

from __future__ import annotations

import datetime as dt
import re
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Booking, Business, Customer, Practitioner, Service

__all__ = [
    "format_phone",
    "normalise_phone",
    "resolve_practitioner",
    "resolve_service",
    "upcoming_bookings_for_phone",
]

# Words a caller wraps a service name in that carry no meaning for matching.
_FILLER = frozenset(
    {
        "a",
        "an",
        "the",
        "for",
        "please",
        "plz",
        "book",
        "booking",
        "me",
        "my",
        "i",
        "want",
        "need",
        "like",
        "would",
        "to",
        "get",
        "have",
        "appointment",
        "appointments",
        "slot",
        "slots",
        "session",
        "some",
        "chahiye",
        "karna",
        "hai",
        "ka",
        "ki",
    }
)

# Below this, a fuzzy match is a mis-hearing rather than a near miss. Tuned so
# "consultaton" matches Consultation but "haircut" never matches "Health check".
_FUZZY_CUTOFF = 0.72


def _normalise(text: str) -> str:
    lowered = re.sub(r"[^\w\s]+", " ", text.casefold())
    return re.sub(r"\s+", " ", lowered).strip()


def _keywords(text: str) -> str:
    """Normalise and drop filler, so "a consultation please" -> "consultation"."""
    words = [w for w in _normalise(text).split() if w not in _FILLER]
    return " ".join(words)


def _similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, left, right).ratio()


async def resolve_service(
    session: AsyncSession, business: Business, said: str
) -> tuple[Service | None, list[Service]]:
    """Find the service a caller meant.

    Tried in order: an exact name match, an alias, one name containing the
    other, then a fuzzy match above `_FUZZY_CUTOFF`. Returns the match (or
    None) together with every service the business offers, so a caller who
    cannot be matched can be told what is actually available.
    """
    services = list(
        await session.scalars(
            select(Service)
            .options(selectinload(Service.practitioners))
            .where(Service.business_id == business.id)
            .order_by(Service.name)
        )
    )
    query = _keywords(said)
    if not query:
        return None, services

    # 1. Exact, on the normalised name.
    for service in services:
        if _keywords(service.name) == query:
            return service, services

    # 2. An alias the business has declared.
    for service in services:
        if any(_keywords(alias) == query for alias in (service.aliases or [])):
            return service, services

    # 3. Containment, either way round: "hair colour appointment" -> Hair
    #    colour, and "colour" -> Hair colour.
    contained = [
        service
        for service in services
        if query in _keywords(service.name) or _keywords(service.name) in query
    ]
    if len(contained) == 1:
        return contained[0], services

    # 4. Containment against an alias.
    alias_hits = [
        service
        for service in services
        if any(
            query in _keywords(alias) or _keywords(alias) in query
            for alias in (service.aliases or [])
        )
    ]
    if len(alias_hits) == 1:
        return alias_hits[0], services

    # 5. Fuzzy, against names and aliases, to survive a mis-hearing.
    best: tuple[float, Service | None] = (0.0, None)
    for service in services:
        candidates = [service.name, *(service.aliases or [])]
        score = max(_similarity(query, _keywords(c)) for c in candidates)
        if score > best[0]:
            best = (score, service)
    if best[0] >= _FUZZY_CUTOFF:
        return best[1], services

    return None, services


async def resolve_practitioner(
    session: AsyncSession, business: Business, said: str | None
) -> tuple[Practitioner | None, bool]:
    """Find a named practitioner.

    Returns `(practitioner, was_named)`. `was_named` separates "the caller
    did not ask for anyone" from "the caller asked for someone we do not have"
    — the first is fine, the second needs saying.
    """
    if not said or not said.strip():
        return None, False

    people = list(
        await session.scalars(
            select(Practitioner)
            .where(Practitioner.business_id == business.id)
            .where(Practitioner.active.is_(True))
            .order_by(Practitioner.name)
        )
    )
    # Titles are how a caller refers to someone ("Dr. Nadia"), but they are not
    # part of the name, so they are stripped before matching.
    query = _normalise(said)
    for prefix in ("dr", "doctor", "mr", "mrs", "ms", "miss"):
        query = re.sub(rf"^{prefix}\s+", "", query).strip()
    if not query:
        return None, False

    for person in people:
        if _normalise(person.name) == query:
            return person, True
    # A first name alone is the common case: "Nadia", "Hina".
    for person in people:
        parts = _normalise(person.name).split()
        if query in parts:
            return person, True
    for person in people:
        if query in _normalise(person.name):
            return person, True

    best: tuple[float, Practitioner | None] = (0.0, None)
    for person in people:
        score = _similarity(query, _normalise(person.name))
        if score > best[0]:
            best = (score, person)
    if best[0] >= _FUZZY_CUTOFF:
        return best[1], True

    return None, True


# ---------------------------------------------------------------------------
# Phone numbers
# ---------------------------------------------------------------------------


def normalise_phone(said: str) -> str | None:
    """Canonicalise a Pakistani mobile number to 11 digits, or None.

    Accepts the shapes a caller or a speech engine produces — `0300 0000001`,
    `03000000001`, `+92 300 0000001`, `92-300-0000001` — and returns
    `03000000001`. Stored and compared in this form so a lookup is an indexed
    equality test rather than a scan with string munging.
    """
    digits = re.sub(r"\D", "", said or "")
    if not digits:
        return None
    if digits.startswith("92") and len(digits) == 12:
        digits = "0" + digits[2:]
    elif digits.startswith("3") and len(digits) == 10:
        digits = "0" + digits  # the leading zero is often dropped
    if len(digits) != 11 or not digits.startswith("03"):
        return None
    return digits


def format_phone(phone: str) -> str:
    """`03000000001` -> `0300 0000001`, for reading back and for the UI."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) != 11:
        return phone
    return f"{digits[:4]} {digits[4:]}"


# ---------------------------------------------------------------------------
# Finding a caller's booking
# ---------------------------------------------------------------------------


async def upcoming_bookings_for_phone(
    session: AsyncSession, business: Business, phone: str, now: dt.datetime
) -> list[Booking]:
    """Live, not-yet-finished appointments for a number, soonest first."""
    normalised = normalise_phone(phone)
    if normalised is None:
        return []
    customer = await session.scalar(
        select(Customer)
        .where(Customer.business_id == business.id)
        .where(Customer.phone == normalised)
    )
    if customer is None:
        return []
    rows = await session.scalars(
        select(Booking)
        .options(
            selectinload(Booking.customer),
            selectinload(Booking.practitioner),
            # Rescheduling reads the service's practitioners; a lazy load would
            # raise MissingGreenlet under asyncio.
            selectinload(Booking.service).selectinload(Service.practitioners),
        )
        .where(Booking.customer_id == customer.id)
        .where(Booking.status == "booked")
        .where(Booking.ends_at > now)
        .order_by(Booking.starts_at)
    )
    return list(rows)
