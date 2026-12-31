"""The conversation loop: one caller turn in, one spoken reply out.

A hand-written loop rather than the SDK's tool runner, for one reason: the
gateway has to sit between the model and the tools, and a turn can end with
nothing written and a question waiting for the caller. That is the
human-in-the-loop case the SDK's own docs point at the manual loop for.

One turn:

    words in
      -> append to history (never rewrite it)
      -> ask the model
      -> run every tool it asked for, through the gateway
      -> hand back every tool_result in ONE message
      -> repeat until the model speaks instead of calling a tool
      -> speak the reply

Three properties worth naming:

**Append-only.** Claude Haiku 5.5 runs the preserved-thinking check, which
rejects a history whose earlier turns were edited. Reasoning blocks are
replayed verbatim and turns are only ever appended, so per-turn state — the
date, a pending confirmation — goes in a fresh `system` message each turn
rather than by editing the prompt.

**Parallel tool calls go back together.** When the model asks for two tools in
one turn, both results are returned in a single user message. Splitting them
across two messages is a protocol error.

**The loop is bounded.** `max_tool_rounds` caps the round trips in one turn.
A model stuck in a loop would otherwise keep billing; instead the caller is
offered a callback, which is the honest outcome.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.conversation.gateway import Gateway, GatewayDecision
from app.conversation.prompt import build_system_prompt, turn_state_note
from app.conversation.schema import tool_specs
from app.db.models import CallbackRequest, Conversation, Turn
from app.providers.base import (
    Block,
    LanguageModel,
    Message,
    OpaqueBlock,
    ProviderError,
    Speech,
    TextBlock,
    TextToSpeech,
    TokenUsage,
    ToolResultBlock,
    ToolUseBlock,
)
from app.tools.context import ToolContext

__all__ = ["ConversationLoop", "TurnOutcome", "start_conversation"]

log = logging.getLogger("voicedesk.loop")

# What the assistant says when it genuinely cannot continue. The caller is owed
# an answer even when the model is unavailable.
#
# There are two versions of each because a promise has to be keepable. When the
# caller's number is already known, a real callback request is written and the
# reply says so. When it is not, the reply gives them the clinic's number
# instead of promising a call that nothing would ever make — an earlier version
# promised the callback either way and created nothing, which is exactly the
# gap this whole project exists to close.
TROUBLE = "Sorry, I'm having trouble on my end."
LOOPING = "Sorry, I'm going round in circles on that one."
WILL_CALL_BACK = "I've asked someone to call you back."


def _cannot_continue(reason: str, *, phone_known: bool, business_phone: str) -> str:
    opening = LOOPING if reason == "max_tool_rounds" else TROUBLE
    if phone_known:
        return f"{opening} {WILL_CALL_BACK}"
    return f"{opening} Please call us on {business_phone} and someone will help you."


@dataclass(slots=True)
class TurnOutcome:
    """Everything one caller turn produced."""

    conversation_id: int
    caller_text: str
    reply: Speech
    decisions: list[GatewayDecision] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    cost_usd: float = 0.0
    llm_ms: int = 0
    tts_ms: int = 0
    total_ms: int = 0
    model: str = ""
    # Set when the model declined or the provider failed, so the caller hears
    # something sensible and the staff page can show that it happened.
    degraded: str | None = None

    @property
    def reply_text(self) -> str:
        return self.reply.text

    @property
    def booking_ids(self) -> list[int]:
        return [d.booking_id for d in self.decisions if d.booking_id]

    @property
    def pending_confirmation(self) -> bool:
        return any(d.decision == "previewed" for d in self.decisions)


async def start_conversation(ctx: ToolContext, *, llm_name: str, model: str) -> Conversation:
    """Open a call."""
    conversation = Conversation(
        business_id=ctx.business.id,
        status="active",
        llm_provider=llm_name,
        model=model,
        wire_history=[],
        pending_action=None,
    )
    ctx.session.add(conversation)
    await ctx.session.commit()
    return conversation


class ConversationLoop:
    """Drives one conversation."""

    def __init__(
        self,
        *,
        ctx: ToolContext,
        llm: LanguageModel,
        tts: TextToSpeech,
        conversation: Conversation,
    ) -> None:
        self._ctx = ctx
        self._llm = llm
        self._tts = tts
        self._conversation = conversation
        self._gateway = Gateway(ctx, conversation)

    # -- one caller turn ----------------------------------------------------

    async def say(self, caller_text: str, *, language: str | None = None) -> TurnOutcome:
        """The caller said something; produce the spoken reply."""
        started = time.perf_counter()
        text = (caller_text or "").strip()
        if not text:
            return await self._finish(
                caller_text="",
                reply_text="Sorry, I didn't catch that. Could you say it again?",
                decisions=[],
                usage=TokenUsage(),
                llm_ms=0,
                started=started,
            )

        if language and not self._conversation.language:
            self._conversation.language = language

        history = self._load_history()
        # Appended, never substituted: the per-turn note is its own message, so
        # earlier turns stay byte-identical to what the model last saw.
        history.append(
            Message.text("system", turn_state_note(self._ctx, pending=self._pending_read_back()))
        )
        history.append(Message.text("user", text))

        decisions: list[GatewayDecision] = []
        usage = TokenUsage()
        llm_ms = 0
        degraded: str | None = None
        reply_text = ""
        turn_index = await self._next_turn_index()

        for round_number in range(self._ctx.settings.max_tool_rounds):
            try:
                reply = await self._llm.reply(
                    system=build_system_prompt(self._ctx),
                    messages=history,
                    tools=tool_specs(),
                    now=self._ctx.now,
                )
            except ProviderError as exc:
                log.warning("provider failed on round %d: %s", round_number, exc)
                degraded = f"provider_error: {exc}"
                break

            usage = usage + reply.usage
            llm_ms += reply.latency_ms

            # The stop reason is read before the content: a refusal arrives as
            # a normal 200 with nothing usable in it, and Claude Haiku 5.5 has
            # no server-side fallback to have caught it.
            if reply.refused:
                log.warning("the model declined the request")
                degraded = "refusal"
                break
            if reply.stop_reason == "schema_enforcement_failed":
                # The model could not satisfy a strict schema. Nothing it asked
                # for is trustworthy, so none of it is run.
                log.warning("schema enforcement failed; discarding the turn")
                degraded = "schema_enforcement_failed"
                break

            history.append(Message(role="assistant", content=reply.content))

            calls = reply.tool_calls
            if not calls:
                reply_text = reply.text
                break

            results: list[Block] = []
            for call in calls:
                decision = await self._gateway.run(call, turn_index=turn_index)
                decisions.append(decision)
                results.append(
                    ToolResultBlock(
                        tool_use_id=call.id,
                        content=decision.result.to_json(),
                        is_error=not decision.result.ok,
                    )
                )
            # One message carrying every result. Two messages would be a
            # protocol error when the model called two tools at once.
            history.append(Message(role="user", content=tuple(results)))
        else:
            log.warning("gave up after %d tool rounds", self._ctx.settings.max_tool_rounds)
            degraded = "max_tool_rounds"

        self._save_history(history)
        self._remember_caller(decisions)

        if degraded is not None:
            # Nothing usable came back. Leave the caller with something they can
            # act on, and make the promise true before making it.
            reply_text = await self._cannot_continue(degraded)
        elif not reply_text:
            # The model called tools and then said nothing. Rather than play
            # silence, the last tool's own message is spoken — it is already
            # written to be said out loud.
            reply_text = (
                decisions[-1].result.message
                if decisions
                else await self._cannot_continue("said_nothing")
            )
        return await self._finish(
            caller_text=text,
            reply_text=reply_text,
            decisions=decisions,
            usage=usage,
            llm_ms=llm_ms,
            started=started,
            degraded=degraded,
            model=self._llm.model,
        )

    async def _cannot_continue(self, reason: str) -> str:
        """Say the assistant has failed, and leave the caller somewhere to go.

        When the number is known, a real callback request is written and the
        reply says so. When it is not, the reply gives the clinic's number
        rather than promising a call nothing would make.
        """
        phone = self._conversation.phone
        if phone:
            request = CallbackRequest(
                business_id=self._ctx.business.id,
                customer_name=self._conversation.customer_name or "",
                phone=phone,
                reason=(
                    f"The assistant could not finish the call ({reason}). "
                    f"Last thing the caller said: "
                    f"{self._last_caller_words() or 'nothing recorded'}"
                ),
                status="open",
            )
            self._ctx.session.add(request)
            await self._ctx.session.commit()
            log.info("callback %s raised for %s after %s", request.id, phone, reason)

        return _cannot_continue(
            reason,
            phone_known=bool(phone),
            business_phone=self._ctx.business.phone,
        )

    def _last_caller_words(self) -> str:
        for message in reversed(self._conversation.wire_history or []):
            if message.get("role") == "user":
                for block in message.get("content", []):
                    if block.get("kind") == "text" and block.get("text"):
                        return str(block["text"])[:200]
        return ""

    # -- history ------------------------------------------------------------

    def _load_history(self) -> list[Message]:
        """The wire history, or a fresh one if it belongs to another model.

        Reasoning blocks are tied to the model that wrote them. Replaying a
        Haiku conversation to a different model would hand it blocks it cannot
        read; starting again is the honest alternative to silently editing the
        history, which the preserved-thinking check rejects anyway.
        """
        if (
            self._conversation.llm_provider != self._llm.name
            or self._conversation.model != self._llm.model
        ):
            log.info(
                "history was written by %s/%s, now talking to %s/%s — starting fresh",
                self._conversation.llm_provider,
                self._conversation.model,
                self._llm.name,
                self._llm.model,
            )
            self._conversation.llm_provider = self._llm.name
            self._conversation.model = self._llm.model
            return []
        return [_decode_message(m) for m in (self._conversation.wire_history or [])]

    def _save_history(self, history: list[Message]) -> None:
        self._conversation.wire_history = [_encode_message(m) for m in history]

    def _pending_read_back(self) -> str | None:
        pending = self._conversation.pending_action
        return pending["read_back"] if pending else None

    def _remember_caller(self, decisions: list[GatewayDecision]) -> None:
        """Note who is on the line, once a tool has established it.

        Taken from tool results rather than from the model's words: the phone
        number on the conversation should be one that was actually accepted and
        normalised, not one that was misheard.
        """
        for decision in decisions:
            data = decision.result.data
            phone = data.get("phone")
            if phone and not self._conversation.phone:
                self._conversation.phone = str(phone).replace(" ", "")
            name = data.get("customer_name")
            if name and not self._conversation.customer_name:
                self._conversation.customer_name = str(name)

    # -- persistence --------------------------------------------------------

    async def _next_turn_index(self) -> int:
        highest = await self._ctx.session.scalar(
            select(Turn.index)
            .where(Turn.conversation_id == self._conversation.id)
            .order_by(Turn.index.desc())
            .limit(1)
        )
        return (highest or 0) + 1

    async def _finish(
        self,
        *,
        caller_text: str,
        reply_text: str,
        decisions: list[GatewayDecision],
        usage: TokenUsage,
        llm_ms: int,
        started: float,
        degraded: str | None = None,
        model: str = "",
    ) -> TurnOutcome:
        spoke_at = time.perf_counter()
        reply = await self._tts.speak(reply_text, language=self._conversation.language)
        tts_ms = int((time.perf_counter() - spoke_at) * 1000)
        total_ms = int((time.perf_counter() - started) * 1000)

        cost = self._ctx.settings.prices.cost_usd(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cache_write_tokens=usage.cache_write_tokens,
        )

        index = await self._next_turn_index()
        if caller_text:
            self._ctx.session.add(
                Turn(
                    conversation_id=self._conversation.id,
                    index=index,
                    role="caller",
                    text=caller_text,
                    created_at=self._ctx.now,
                )
            )
            index += 1
        self._ctx.session.add(
            Turn(
                conversation_id=self._conversation.id,
                index=index,
                role="assistant",
                text=reply_text,
                # The turn's own instant, not the database's clock. Every other
                # time in this system comes from ctx.now — opening hours, "tomorrow",
                # whether a slot is in the past — and a transcript stamped from a
                # different clock cannot be lined up against any of them.
                created_at=self._ctx.now,
                llm_ms=llm_ms,
                tts_ms=tts_ms,
                total_ms=total_ms,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cache_write_tokens=usage.cache_write_tokens,
                cost_usd=cost,
            )
        )
        await self._ctx.session.commit()

        return TurnOutcome(
            conversation_id=self._conversation.id,
            caller_text=caller_text,
            reply=reply,
            decisions=decisions,
            usage=usage,
            cost_usd=cost,
            llm_ms=llm_ms,
            tts_ms=tts_ms,
            total_ms=total_ms,
            model=model or self._llm.model,
            degraded=degraded,
        )

    async def end(self) -> None:
        self._conversation.status = "ended"
        self._conversation.ended_at = self._ctx.now
        self._conversation.pending_action = None
        await self._ctx.session.commit()


# ---------------------------------------------------------------------------
# Wire history, to and from JSON
# ---------------------------------------------------------------------------


def _encode_message(message: Message) -> dict[str, Any]:
    return {"role": message.role, "content": [_encode_block(b) for b in message.content]}


def _encode_block(block: Block) -> dict[str, Any]:
    if isinstance(block, TextBlock):
        return {"kind": "text", "text": block.text}
    if isinstance(block, ToolUseBlock):
        return {"kind": "tool_use", "id": block.id, "name": block.name, "args": block.arguments}
    if isinstance(block, ToolResultBlock):
        return {
            "kind": "tool_result",
            "tool_use_id": block.tool_use_id,
            "content": block.content,
            "is_error": block.is_error,
        }
    if isinstance(block, OpaqueBlock):
        return {"kind": "opaque", "provider": block.provider, "data": block.data}
    raise TypeError(f"cannot store a {type(block).__name__}")


def _decode_message(raw: dict[str, Any]) -> Message:
    return Message(
        role=raw["role"],
        content=tuple(_decode_block(b) for b in raw.get("content", [])),
    )


def _decode_block(raw: dict[str, Any]) -> Block:
    kind = raw.get("kind")
    if kind == "text":
        return TextBlock(raw.get("text", ""))
    if kind == "tool_use":
        return ToolUseBlock(id=raw["id"], name=raw["name"], arguments=raw.get("args") or {})
    if kind == "tool_result":
        return ToolResultBlock(
            tool_use_id=raw["tool_use_id"],
            content=raw.get("content", ""),
            is_error=bool(raw.get("is_error")),
        )
    if kind == "opaque":
        return OpaqueBlock(provider=raw["provider"], data=raw.get("data"))
    raise ValueError(f"unknown stored block kind {kind!r}")
