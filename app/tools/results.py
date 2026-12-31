"""What a tool hands back.

One envelope for every tool, so the conversation loop, the audit log and the
staff page all read results the same way. `message` is short and already
speakable — the model is asked to relay it, not to invent its own wording for
a refusal — while `data` carries the structure the UI needs.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class ResultCode(StrEnum):
    """Why a tool succeeded or refused.

    Codes rather than prose: the conversation loop branches on these, tests
    assert on them, and the wording can change without breaking either.
    """

    OK = "ok"

    # The caller named something that could not be matched.
    SERVICE_UNKNOWN = "service_unknown"
    PRACTITIONER_UNKNOWN = "practitioner_unknown"
    INVALID_TIME = "invalid_time"
    INVALID_PHONE = "invalid_phone"

    # The request was understood and refused by a booking rule.
    IN_THE_PAST = "in_the_past"
    OUTSIDE_OPENING_HOURS = "outside_opening_hours"
    SLOT_TAKEN = "slot_taken"

    # Nothing to act on.
    NO_SLOTS = "no_slots"
    NOTHING_TO_SHOW = "nothing_to_show"
    BOOKING_NOT_FOUND = "booking_not_found"
    AMBIGUOUS_BOOKING = "ambiguous_booking"

    # Decisions made by the gateway rather than by a tool.
    # A write that passed every rule and is waiting for the caller's yes. `ok`
    # is True — the proposal is sound — but nothing has been written.
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    NOTHING_TO_CONFIRM = "nothing_to_confirm"
    TOOL_UNKNOWN = "tool_unknown"
    INVALID_ARGUMENTS = "invalid_arguments"


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    code: ResultCode
    message: str
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def success(cls, message: str, **data: Any) -> ToolResult:
        return cls(ok=True, code=ResultCode.OK, message=message, data=data)

    @classmethod
    def failure(cls, code: ResultCode, message: str, **data: Any) -> ToolResult:
        return cls(ok=False, code=code, message=message, data=data)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        """Serialised for a `tool_result` content block."""
        return json.dumps(self.as_dict(), default=_encode, ensure_ascii=False)


def _encode(value: Any) -> Any:
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__} in a tool result")
