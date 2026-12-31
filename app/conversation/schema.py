"""The tools as the model sees them.

One source of truth, shared with the HTTP layer: these schemas describe exactly
the functions in `app.tools.booking`, and the gateway dispatches by the same
names. Nothing the model can say reaches the database except through one of
these, with arguments the schema allowed.

Every schema sets `additionalProperties: false` and lists its `required` keys,
and every tool is sent with `strict: true`. That combination is what stops an
invented argument — a `date` that is really a time, a `booking_id` that is a
name — from arriving at the booking rules to be refused there.

The descriptions are written for a model about to speak out loud: they say when
to call a tool, what the caller probably said, and what *not* to do. The two
confirm-gated tools say plainly that calling them does not book anything.
"""

from __future__ import annotations

from app.providers.base import ToolSpec

__all__ = [
    "CONFIRM_TOOL",
    "CONFIRM_GATED",
    "READ_TOOLS",
    "TOOL_SPECS",
    "WRITE_TOOLS",
    "tool_specs",
]

CONFIRM_TOOL = "confirm"
CANCEL_PENDING_TOOL = "discard_pending"

# Tools that only look things up. Run immediately, logged, never gated.
READ_TOOLS = frozenset({"check_slots", "list_my_appointments", "get_business_info"})

# Tools that change the diary. The caller hears the details read back and says
# yes before any of these runs.
CONFIRM_GATED = frozenset({"book_appointment", "reschedule_appointment", "cancel_appointment"})

# A write that is not gated: leaving a note for staff is not something a caller
# needs to approve twice, and gating it would make the escape hatch cost an
# extra turn in exactly the situation where the assistant is already stuck.
UNGATED_WRITES = frozenset({"create_callback_request"})

WRITE_TOOLS = CONFIRM_GATED | UNGATED_WRITES


def _string(description: str) -> dict:
    return {"type": "string", "description": description}


def _no_arguments() -> dict:
    return {"type": "object", "properties": {}, "required": [], "additionalProperties": False}


TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="get_business_info",
        description=(
            "Opening hours, address, phone, prices, the staff list and upcoming "
            "public holidays. Call this when the caller asks anything about the "
            "business itself — 'what time do you close?', 'how much is a "
            "consultation?', 'where are you?'. Do not guess any of these."
        ),
        input_schema=_no_arguments(),
    ),
    ToolSpec(
        name="check_slots",
        description=(
            "Free appointment times for one service on one day. Call this before "
            "offering any time — never invent or assume availability. Returns at "
            "most three times; offer them in the caller's own words ('five o'clock "
            "or half past five'). If it refuses, the message says why (closed that "
            "day, a public holiday, fully booked) and that is what to tell the caller."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "service": _string(
                    "What the caller asked for, in their words: 'a consultation', "
                    "'checkup', 'haircut'. Pass it through; do not map it yourself."
                ),
                "date": _string(
                    "The day in the caller's words: 'tomorrow', 'next Monday', "
                    "'Friday', '2027-01-11'. Relative days are resolved against the "
                    "clinic's own timezone, so pass the phrase rather than a date "
                    "you worked out."
                ),
                "time_range": _string(
                    "Optional narrowing: 'morning', 'evening', 'after 3'. Omit when "
                    "the caller did not say."
                ),
                "practitioner": _string(
                    "Optional, only if the caller named someone. Omit otherwise — "
                    "do not pick one for them."
                ),
            },
            "required": ["service", "date"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="book_appointment",
        description=(
            "Propose a booking. THIS DOES NOT BOOK ANYTHING. It checks every rule "
            "and returns the details to read back to the caller. Read them back, "
            "ask 'shall I confirm?', and call 'confirm' only once they say yes. "
            "You must have the caller's name and mobile number before calling this; "
            "ask for them if they have not been given."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "customer_name": _string("The caller's name as they gave it."),
                "phone": _string("Their mobile number as they said it; any spacing is fine."),
                "service": _string("What they want booked, in their words."),
                "start": _string(
                    "The exact starting time. Prefer the ISO timestamp from the "
                    "check_slots result the caller chose; otherwise their phrase, "
                    "e.g. 'tomorrow at 5 pm'."
                ),
                "practitioner": _string("Optional, only if the caller named someone."),
            },
            "required": ["customer_name", "phone", "service", "start"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="reschedule_appointment",
        description=(
            "Propose moving an existing appointment. THIS DOES NOT MOVE ANYTHING — "
            "read the result back, ask the caller to confirm, then call 'confirm'. "
            "Identify the appointment by booking_id, or by phone when the caller "
            "has only one upcoming appointment. If it reports several, read them "
            "out and ask which."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "new_start": _string("The new time: an ISO timestamp or the caller's phrase."),
                "booking_id": {
                    "type": "integer",
                    "description": "The booking number, if the caller has it.",
                },
                "phone": _string("Their mobile number, if they do not have the booking number."),
            },
            "required": ["new_start"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="cancel_appointment",
        description=(
            "Propose cancelling an appointment. THIS DOES NOT CANCEL ANYTHING — "
            "read the result back, ask the caller to confirm, then call 'confirm'. "
            "Identify it by booking_id or by phone, as with rescheduling."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "booking_id": {"type": "integer", "description": "The booking number."},
                "phone": _string("Their mobile number."),
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="list_my_appointments",
        description=(
            "Everything still to come for one mobile number. Call this when the "
            "caller asks what they have booked, or when you need the booking they "
            "mean before changing it."
        ),
        input_schema={
            "type": "object",
            "properties": {"phone": _string("Their mobile number.")},
            "required": ["phone"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=CONFIRM_TOOL,
        description=(
            "Carry out the booking, move or cancellation you last proposed, now "
            "that the caller has said yes. Call this ONLY after you have read the "
            "details back and heard them agree. There is nothing to configure: it "
            "performs exactly what was read out, so it cannot book something the "
            "caller did not hear."
        ),
        input_schema=_no_arguments(),
    ),
    ToolSpec(
        name=CANCEL_PENDING_TOOL,
        description=(
            "Drop the proposal you last read out, because the caller said no or "
            "changed their mind. Nothing is written. Use this before proposing "
            "something different."
        ),
        input_schema=_no_arguments(),
    ),
    ToolSpec(
        name="create_callback_request",
        description=(
            "Leave a note asking a member of staff to ring the caller back. Use "
            "this when the question is outside what these tools can do — an "
            "insurance query, a complaint, a medical question — rather than "
            "guessing an answer. Tell the caller you have done it."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "phone": _string("Their mobile number."),
                "reason": _string("One sentence on what they need, for the staff member."),
                "customer_name": _string("Their name, if given."),
            },
            "required": ["phone", "reason"],
            "additionalProperties": False,
        },
    ),
)


def tool_specs() -> list[ToolSpec]:
    """The tool list sent on every turn.

    Stable order, because the tool block is the first thing in the cached
    prefix: re-ordering it on any turn would invalidate the cache for the whole
    conversation.
    """
    return list(TOOL_SPECS)
