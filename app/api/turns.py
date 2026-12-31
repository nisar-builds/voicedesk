"""The caller's endpoints.

    POST /api/conversations   open a call
    POST /text/turn           the real path: the browser sends recognised words
    POST /voice/turn          audio in, for the server-side STT swap
    POST /api/conversations/{id}/end

`/text/turn` is the default because recognition happens in the browser: no
audio reaches this server, which is why the default pipeline needs no audio
infrastructure and no second key. `/voice/turn` exists for the swap, and says
so plainly when the configured STT does not take audio rather than failing
obscurely.

Retries on 429 and 5xx are the Anthropic SDK's own — it backs off and honours
`retry-after`. There is no second retry loop here: wrapping a client that
already retries just multiplies the wait a caller is sitting through, and a
hand-rolled loop would ignore the header. What this layer adds is the honest
response when retries have been exhausted: a 503 with `retry-after`, and a
spoken reply the caller can act on.
"""

from __future__ import annotations

import base64
import datetime as dt
import logging
import time

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select

from app.api.deps import (
    LlmDep,
    NowDep,
    SessionDep,
    SettingsDep,
    SttDep,
    TtsDep,
    context_for,
)
from app.api.schemas import (
    ConversationOut,
    CostOut,
    StartConversation,
    TextTurnIn,
    ToolCallOut,
    TurnReply,
)
from app.conversation import ConversationLoop, TurnOutcome, start_conversation
from app.db.models import Conversation, Turn
from app.providers.base import ProviderError, Transcript
from app.realtime import conversation_lock, hub
from app.tools.context import ToolContext

__all__ = ["router"]

log = logging.getLogger("voicedesk.api")

router = APIRouter(tags=["caller"])

# Audio the browser realistically sends from one utterance. Generous enough for
# a long sentence, small enough that a bad request cannot exhaust memory.
MAX_AUDIO_BYTES = 8 * 1024 * 1024

# FastAPI reads multipart fields from these markers in the signature. Bound
# once here because ruff's B008 is right in general — a call in a default is
# evaluated at import — and these are the deliberate exception.
AUDIO_FILE = File(...)
CONVERSATION_FIELD = Form(...)
LANGUAGE_FIELD = Form(default=None)


# ---------------------------------------------------------------------------
# Opening and closing a call
# ---------------------------------------------------------------------------


@router.post("/api/conversations", response_model=ConversationOut, status_code=201)
async def open_conversation(
    body: StartConversation,
    session: SessionDep,
    settings: SettingsDep,
    now: NowDep,
    llm: LlmDep,
    stt: SttDep,
    tts: TtsDep,
) -> ConversationOut:
    """Start a call and tell the page how this pipeline is wired.

    The page needs to know whether to speak the reply itself or play audio the
    server returns, and whether `/voice/turn` is available at all. Feature
    detection on the client is guesswork; the server already knows.
    """
    ctx = await context_for(session, settings, now, slug=body.business)
    conversation = await start_conversation(ctx, llm_name=llm.name, model=llm.model)
    if body.language:
        conversation.language = body.language
        await session.commit()

    hub.publish(
        "conversation.started",
        {"conversation_id": conversation.id, "business": ctx.business.slug},
    )
    return _conversation_out(conversation, ctx, stt=stt, tts=tts)


@router.post("/api/conversations/{conversation_id}/end", status_code=204)
async def end_conversation(
    conversation_id: int,
    session: SessionDep,
    settings: SettingsDep,
    now: NowDep,
    llm: LlmDep,
    tts: TtsDep,
) -> None:
    """Hang up. Anything still awaiting confirmation is dropped, not kept."""
    conversation = await _load(session, conversation_id)
    ctx = await context_for(session, settings, now, business_id=conversation.business_id)
    loop = ConversationLoop(ctx=ctx, llm=llm, tts=tts, conversation=conversation)
    await loop.end()
    hub.publish("conversation.ended", {"conversation_id": conversation.id})


# ---------------------------------------------------------------------------
# A turn
# ---------------------------------------------------------------------------


@router.post("/text/turn", response_model=TurnReply)
async def text_turn(
    body: TextTurnIn,
    session: SessionDep,
    settings: SettingsDep,
    now: NowDep,
    llm: LlmDep,
    tts: TtsDep,
) -> TurnReply:
    """The caller said something; answer it.

    This is the path the browser uses: it recognised the speech itself, so what
    arrives here is text.
    """
    return await _run_turn(
        conversation_id=body.conversation_id,
        transcript=Transcript(text=body.text, language=body.language),
        session=session,
        settings=settings,
        now=now,
        llm=llm,
        tts=tts,
        stt_ms=None,
    )


@router.post("/voice/turn", response_model=TurnReply)
async def voice_turn(
    session: SessionDep,
    settings: SettingsDep,
    now: NowDep,
    stt: SttDep,
    llm: LlmDep,
    tts: TtsDep,
    conversation_id: int = CONVERSATION_FIELD,
    language: str | None = LANGUAGE_FIELD,
    audio: UploadFile = AUDIO_FILE,
) -> TurnReply:
    """Audio in. Only for the server-side STT swap.

    On the default path this returns 400 with the variable to change, because
    silently transcribing nothing would look like the assistant ignoring the
    caller.
    """
    if not getattr(stt, "accepts_audio", True):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"STT_PROVIDER={stt.name} does not accept audio: the browser recognises "
                "speech itself. Post the recognised text to /text/turn, or set "
                "VOICEDESK_STT_PROVIDER=openai to transcribe on the server."
            ),
        )

    raw = await audio.read()
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="no audio was sent")
    if len(raw) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"audio is larger than {MAX_AUDIO_BYTES // (1024 * 1024)} MB",
        )

    started = time.perf_counter()
    try:
        transcript = await stt.transcribe(
            raw,
            content_type=audio.content_type or "audio/webm",
            language=language,
        )
    except ProviderError as exc:
        raise _unavailable(exc, "transcription") from exc
    stt_ms = int((time.perf_counter() - started) * 1000)

    if not transcript.text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="nothing could be heard in that recording",
        )

    return await _run_turn(
        conversation_id=conversation_id,
        transcript=transcript,
        session=session,
        settings=settings,
        now=now,
        llm=llm,
        tts=tts,
        stt_ms=stt_ms,
    )


async def _run_turn(
    *,
    conversation_id: int,
    transcript: Transcript,
    session: SessionDep,
    settings: SettingsDep,
    now: dt.datetime,
    llm: LlmDep,
    tts: TtsDep,
    stt_ms: int | None,
) -> TurnReply:
    conversation = await _load(session, conversation_id)
    if conversation.status != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"conversation {conversation_id} has ended",
        )

    ctx = await context_for(session, settings, now, business_id=conversation.business_id)

    # One turn at a time per call. Two at once would interleave appends to the
    # wire history, and both could reach `confirm`.
    async with conversation_lock(conversation_id):
        loop = ConversationLoop(ctx=ctx, llm=llm, tts=tts, conversation=conversation)
        outcome = await loop.say(transcript.text, language=transcript.language)

    await _record_stt(ctx, outcome, stt_ms)
    await session.commit()

    _publish(outcome, conversation, stt_ms)
    return _reply(outcome, conversation, stt_ms)


async def _record_stt(ctx: ToolContext, outcome: TurnOutcome, stt_ms: int | None) -> None:
    """Attribute the recognition time to the turn it belongs to.

    The loop cannot measure this — recognition happened before the loop was
    called, in the browser or in `/voice/turn` — so it is written on afterwards
    rather than guessed at inside the loop. Without this the staff page's
    latency column would under-report every turn by the slowest stage.

    `None` means this server did not transcribe anything, which is the normal
    browser path. Zero means it did and was quicker than a millisecond — a
    measurement, not an absence, so it is still recorded. Treating the two the
    same would leave the column empty on a fast machine.
    """
    if stt_ms is None:
        return
    turn = await ctx.session.scalar(
        select(Turn)
        .where(Turn.conversation_id == outcome.conversation_id, Turn.role == "assistant")
        .order_by(Turn.index.desc())
        .limit(1)
    )
    if turn is not None:
        turn.stt_ms = stt_ms
        turn.total_ms = (turn.total_ms or 0) + stt_ms


# ---------------------------------------------------------------------------
# Shaping the answer
# ---------------------------------------------------------------------------


def _reply(outcome: TurnOutcome, conversation: Conversation, stt_ms: int | None) -> TurnReply:
    audio = outcome.reply.audio
    measured_stt = stt_ms or 0
    return TurnReply(
        conversation_id=outcome.conversation_id,
        caller_text=outcome.caller_text,
        reply_text=outcome.reply_text,
        reply_audio_base64=base64.b64encode(audio).decode() if audio else None,
        reply_audio_content_type=outcome.reply.content_type or None,
        spoken_by=outcome.reply.spoken_by,
        language=conversation.language,
        awaiting_confirmation=conversation.pending_action is not None,
        tool_calls=[
            ToolCallOut(
                tool=d.tool,
                decision=d.decision,
                ok=d.result.ok,
                code=str(d.result.code),
                booking_id=d.booking_id,
            )
            for d in outcome.decisions
        ],
        cost=CostOut(
            input_tokens=outcome.usage.input_tokens,
            output_tokens=outcome.usage.output_tokens,
            cache_read_tokens=outcome.usage.cache_read_tokens,
            cache_write_tokens=outcome.usage.cache_write_tokens,
            usd=outcome.cost_usd,
            stt_ms=measured_stt,
            llm_ms=outcome.llm_ms,
            tts_ms=outcome.tts_ms,
            total_ms=outcome.total_ms + measured_stt,
        ),
        model=outcome.model,
        degraded=outcome.degraded,
    )


def _publish(outcome: TurnOutcome, conversation: Conversation, stt_ms: int | None) -> None:
    """Tell the staff pages what just happened.

    Published from here rather than from inside the loop, so the loop has no
    idea websockets exist and stays testable without one.
    """
    hub.publish(
        "turn",
        {
            "conversation_id": outcome.conversation_id,
            "caller_text": outcome.caller_text,
            "reply_text": outcome.reply_text,
            "customer_name": conversation.customer_name,
            "phone": conversation.phone,
            "awaiting_confirmation": conversation.pending_action is not None,
            "degraded": outcome.degraded,
            "cost_usd": outcome.cost_usd,
            "stt_ms": stt_ms or 0,
            "llm_ms": outcome.llm_ms,
            "tts_ms": outcome.tts_ms,
            "total_ms": outcome.total_ms + (stt_ms or 0),
            "input_tokens": outcome.usage.input_tokens,
            "output_tokens": outcome.usage.output_tokens,
            "model": outcome.model,
        },
    )
    for decision in outcome.decisions:
        if decision.booking_id:
            hub.publish(
                "booking.changed",
                {
                    "conversation_id": outcome.conversation_id,
                    "booking_id": decision.booking_id,
                    "tool": decision.tool,
                    "decision": decision.decision,
                },
            )
        if decision.tool == "create_callback_request" and decision.result.ok:
            hub.publish(
                "callback.created",
                {
                    "conversation_id": outcome.conversation_id,
                    "callback_id": decision.result.data.get("callback_id"),
                },
            )
    if outcome.degraded and conversation.phone:
        # The loop raised a callback of its own; the staff page should see it.
        hub.publish(
            "callback.created",
            {"conversation_id": outcome.conversation_id, "reason": outcome.degraded},
        )


# ---------------------------------------------------------------------------
# Small shared pieces
# ---------------------------------------------------------------------------


async def _load(session: SessionDep, conversation_id: int) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no conversation {conversation_id}",
        )
    return conversation


def _conversation_out(conversation: Conversation, ctx: ToolContext, *, stt, tts) -> ConversationOut:
    return ConversationOut(
        id=conversation.id,
        business=ctx.business.slug,
        status=conversation.status,
        language=conversation.language,
        llm_provider=conversation.llm_provider,
        model=conversation.model,
        tts_provider=tts.name,
        stt_accepts_audio=bool(getattr(stt, "accepts_audio", True)),
        started_at=conversation.started_at,
    )


def _unavailable(exc: ProviderError, stage: str) -> HTTPException:
    """A provider that is down, reported as something a client can act on.

    503 with `retry-after` when trying again could help, 502 when it could not.
    The distinction matters: a browser that retries a permanent failure just
    keeps the caller waiting in silence.
    """
    if exc.retryable:
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{stage} is temporarily unavailable: {exc}",
            headers={"Retry-After": "5"},
        )
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"{stage} failed: {exc}")
