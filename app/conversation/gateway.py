"""The single enforcement layer.

Every tool the model asks for comes through here, and here is where the
decisions are made that the model is not allowed to make:

* **Read or write.** A lookup runs immediately. A booking, a move or a
  cancellation does not.
* **Preview before write.** A confirm-gated tool is run *for real* inside a
  savepoint and then rolled back. What comes back is the read-back the caller
  hears — produced by the same code, against the same live diary, that
  confirming will run. There is no second copy of the booking rules to drift
  out of step, and a preview that says "booked for five o'clock" is a promise
  the database has already agreed to.
* **Confirm.** `confirm` re-runs the pending call for real. Re-running it
  re-checks everything, so a slot taken during the read-back is caught rather
  than overwritten.
* **Audit.** Every request is logged — executed, previewed, confirmed,
  discarded or refused — with its arguments and its outcome. The refusals are
  the interesting rows.

Because the model has no way to write except by proposing and then confirming,
a model that skips the read-back, mishears a yes, or decides to be helpful
cannot book anything. That property is structural, not prompted.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from app.conversation.schema import (
    CANCEL_PENDING_TOOL,
    CONFIRM_GATED,
    CONFIRM_TOOL,
    READ_TOOLS,
    UNGATED_WRITES,
)
from app.db.models import Conversation, ToolCall
from app.providers.base import ToolUseBlock
from app.tools import (
    ResultCode,
    ToolContext,
    ToolResult,
    book_appointment,
    cancel_appointment,
    check_slots,
    create_callback_request,
    get_business_info,
    list_my_appointments,
    reschedule_appointment,
)

__all__ = ["Gateway", "GatewayDecision"]

log = logging.getLogger("voicedesk.gateway")

# The dispatch table. A name the model invents is not here, so it cannot reach
# anything — the refusal is a lookup miss, not a guess about intent.
HANDLERS = {
    "check_slots": check_slots,
    "book_appointment": book_appointment,
    "reschedule_appointment": reschedule_appointment,
    "cancel_appointment": cancel_appointment,
    "list_my_appointments": list_my_appointments,
    "get_business_info": get_business_info,
    "create_callback_request": create_callback_request,
}


@dataclass(frozen=True, slots=True)
class GatewayDecision:
    """What the gateway did, and what the model is told."""

    tool: str
    decision: str
    result: ToolResult
    # Set when this decision wrote something, so the staff page can link the
    # conversation to the booking it produced.
    booking_id: int | None = None
    # What actually ran, when that differs from what the model typed. A
    # `confirm` call carries no arguments of its own; the audit row records the
    # proposal it executed, so the trail reads as one action in two steps.
    arguments: dict[str, Any] | None = None

    @property
    def wrote(self) -> bool:
        return self.decision in ("executed", "confirmed") and self.tool not in READ_TOOLS


class Gateway:
    """Runs tools on behalf of one conversation."""

    def __init__(self, ctx: ToolContext, conversation: Conversation) -> None:
        self._ctx = ctx
        self._conversation = conversation

    # -- the one entry point ------------------------------------------------

    async def run(self, call: ToolUseBlock, *, turn_index: int) -> GatewayDecision:
        started = time.perf_counter()
        decision = await self._decide(call)
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        self._ctx.session.add(
            ToolCall(
                conversation_id=self._conversation.id,
                turn_index=turn_index,
                # The effective tool, not the verb the model typed: a
                # `confirm` is logged as the booking it performed, so the
                # previewed and confirmed rows pair up.
                name=decision.tool,
                arguments=_loggable(
                    decision.arguments if decision.arguments is not None else call.arguments
                ),
                decision=decision.decision,
                ok=decision.result.ok,
                code=str(decision.result.code),
                message=decision.result.message[:2000],
                booking_id=decision.booking_id,
                duration_ms=elapsed_ms,
            )
        )
        await self._ctx.session.commit()

        log.info(
            "tool=%s decision=%s ok=%s code=%s %dms",
            call.name,
            decision.decision,
            decision.result.ok,
            decision.result.code,
            elapsed_ms,
        )
        return decision

    async def _decide(self, call: ToolUseBlock) -> GatewayDecision:
        name = call.name

        if name == CONFIRM_TOOL:
            return await self._confirm()
        if name == CANCEL_PENDING_TOOL:
            return self._discard()

        handler = HANDLERS.get(name)
        if handler is None:
            return GatewayDecision(
                tool=name,
                decision="refused",
                result=ToolResult.failure(
                    ResultCode.TOOL_UNKNOWN,
                    f"There is no tool called '{name}'.",
                    asked_for=name,
                ),
            )

        if name in READ_TOOLS or name in UNGATED_WRITES:
            result = await self._execute(handler, call.arguments)
            return GatewayDecision(
                tool=name,
                decision="executed" if result.ok else "refused",
                result=result,
                booking_id=result.data.get("booking_id") if result.ok else None,
            )

        if name in CONFIRM_GATED:
            return await self._preview(name, handler, call.arguments)

        # A tool that exists but has not been classified. Refusing is the only
        # safe answer: an unclassified tool might write, and the default must
        # never be "run it and find out".
        return GatewayDecision(
            tool=name,
            decision="refused",
            result=ToolResult.failure(
                ResultCode.TOOL_UNKNOWN,
                f"'{name}' is not available on this line.",
                asked_for=name,
            ),
        )

    # -- reads and ungated writes -------------------------------------------

    async def _execute(
        self, handler: Any, arguments: dict[str, Any], *, durable: bool = True
    ) -> ToolResult:
        # `durable` is the caller's to decide, and must not be reset here: a
        # preview sets it to False around a savepoint, and an earlier version
        # of this method overwrote that — so the "preview" committed for real
        # and then tried to roll back a savepoint the commit had already
        # closed. The tests in tests/test_conversation.py are what caught it.
        self._ctx.autocommit = durable
        try:
            return await handler(self._ctx, **arguments)
        except TypeError as exc:
            # A `strict` schema should make this unreachable; if it happens,
            # the model is told plainly rather than the request 500-ing.
            return ToolResult.failure(
                ResultCode.INVALID_ARGUMENTS,
                f"I couldn't use those details: {exc}",
                asked_for=_loggable(arguments),
            )

    # -- the gated writes ----------------------------------------------------

    async def _preview(self, name: str, handler: Any, arguments: dict[str, Any]) -> GatewayDecision:
        """Run the write for real, keep the answer, undo the work.

        Every rule is checked against the live diary: if the preview says yes,
        the slot was genuinely free a moment ago and every rule genuinely
        passed. If it says no, the caller hears the real reason instead of a
        read-back for a booking that was never possible.
        """
        savepoint = await self._ctx.session.begin_nested()
        try:
            result = await self._execute(handler, arguments, durable=False)
        finally:
            self._ctx.autocommit = True
            if savepoint.is_active:
                await savepoint.rollback()

        if not result.ok:
            # Refused on the rules. Nothing is pending and nothing was written.
            self._conversation.pending_action = None
            return GatewayDecision(tool=name, decision="refused", result=result)

        # A new booking's number is provisional until the real write, so it is
        # not offered back. An existing appointment's number is real and stays.
        details = dict(result.data)
        if name == "book_appointment":
            details.pop("booking_id", None)

        self._conversation.pending_action = {
            "tool": name,
            "arguments": _loggable(arguments),
            "read_back": result.message,
            "details": _loggable(details),
            "proposed_at": self._ctx.now.isoformat(),
        }

        return GatewayDecision(
            tool=name,
            decision="previewed",
            result=ToolResult(
                ok=True,
                code=ResultCode.AWAITING_CONFIRMATION,
                message=(
                    f"NOT DONE YET. {result.message} "
                    "Read these details back to the caller, ask them to confirm, "
                    "and call confirm only once they say yes."
                ),
                data=details,
            ),
        )

    async def _confirm(self) -> GatewayDecision:
        pending = self._conversation.pending_action
        if not pending:
            return GatewayDecision(
                tool=CONFIRM_TOOL,
                decision="refused",
                result=ToolResult.failure(
                    ResultCode.NOTHING_TO_CONFIRM,
                    "There is nothing waiting to be confirmed. Propose the booking "
                    "first and read it back to the caller.",
                ),
            )

        name = pending["tool"]
        handler = HANDLERS[name]
        # Re-run for real. This re-checks every rule, so a slot taken while the
        # caller was being read the details is caught here rather than written
        # over — the one moment where a stale preview could do harm.
        result = await self._execute(handler, pending["arguments"])
        self._conversation.pending_action = None

        return GatewayDecision(
            tool=name,
            decision="confirmed" if result.ok else "refused",
            result=result,
            booking_id=result.data.get("booking_id") if result.ok else None,
            arguments=pending["arguments"],
        )

    def _discard(self) -> GatewayDecision:
        had = self._conversation.pending_action is not None
        self._conversation.pending_action = None
        return GatewayDecision(
            tool=CANCEL_PENDING_TOOL,
            decision="discarded",
            result=ToolResult.success(
                "Dropped — nothing was booked." if had else "There was nothing pending.",
                discarded=had,
            ),
        )

    # -- what the model is told about the pending proposal -------------------

    @property
    def pending_read_back(self) -> str | None:
        pending = self._conversation.pending_action
        return pending["read_back"] if pending else None


def _loggable(value: Any) -> Any:
    """Make a value safe to store as JSON, whatever the model sent."""
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return _coerce(value)
    return value


def _coerce(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _coerce(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_coerce(v) for v in value]
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)
