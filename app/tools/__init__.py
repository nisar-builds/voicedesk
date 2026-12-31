"""The booking tools: one source of truth for what the assistant can do.

Each function here is the *only* implementation of its action. The API, the
tests and (from Phase 3) the language model all reach the same code, so a rule
cannot hold in one path and leak in another.

Rules live in these functions, not in the system prompt. A model that forgets
to ask "shall I confirm?" still cannot book in the past, outside opening hours
or over someone else's appointment.
"""

from app.tools.booking import (
    book_appointment,
    cancel_appointment,
    check_slots,
    create_callback_request,
    get_business_info,
    list_my_appointments,
    reschedule_appointment,
)
from app.tools.context import ToolContext, build_context
from app.tools.results import ResultCode, ToolResult

__all__ = [
    "ResultCode",
    "ToolContext",
    "ToolResult",
    "book_appointment",
    "build_context",
    "cancel_appointment",
    "check_slots",
    "create_callback_request",
    "get_business_info",
    "list_my_appointments",
    "reschedule_appointment",
]
