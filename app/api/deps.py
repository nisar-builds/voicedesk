"""Shared dependencies.

The providers are built once, at startup, and reused for every request: an
HTTP client that is rebuilt per request loses its connection pool, which on a
voice call is latency the caller hears.

The `ToolContext`, by contrast, is per request — it carries the session and the
instant the turn happened, and both belong to one turn.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db.session import get_session
from app.providers import (
    LanguageModel,
    SpeechToText,
    TextToSpeech,
    build_language_model,
    build_speech_to_text,
    build_text_to_speech,
)
from app.tools.context import ToolContext, build_context

__all__ = [
    "LlmDep",
    "NowDep",
    "SessionDep",
    "SettingsDep",
    "SttDep",
    "ToolContextDep",
    "TtsDep",
    "build_providers",
    "context_for",
    "get_now",
    "tool_context",
]

SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def build_providers(settings: Settings) -> dict[str, object]:
    """Construct the three providers once. Called from the app's lifespan.

    None of them opens a connection here — the Claude client is built lazily on
    its first call — so startup still needs no API key.
    """
    return {
        "stt": build_speech_to_text(settings),
        "llm": build_language_model(settings),
        "tts": build_text_to_speech(settings),
    }


def _provider(request: Request, which: str) -> object:
    providers = getattr(request.app.state, "providers", None)
    if not providers:  # pragma: no cover - only if lifespan did not run
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="providers are not configured",
        )
    return providers[which]


def get_stt(request: Request) -> SpeechToText:
    return _provider(request, "stt")  # type: ignore[return-value]


def get_llm(request: Request) -> LanguageModel:
    return _provider(request, "llm")  # type: ignore[return-value]


def get_tts(request: Request) -> TextToSpeech:
    return _provider(request, "tts")  # type: ignore[return-value]


SttDep = Annotated[SpeechToText, Depends(get_stt)]
LlmDep = Annotated[LanguageModel, Depends(get_llm)]
TtsDep = Annotated[TextToSpeech, Depends(get_tts)]


def get_now() -> dt.datetime:
    """The instant this request happened.

    A dependency rather than a call to the clock inside each endpoint, so a
    test can pin the whole API to a fixed Wednesday the way the unit tests do.
    Otherwise every test asserting on "tomorrow evening" would pass or fail
    depending on the day of the week it was run.
    """
    return dt.datetime.now(dt.UTC)


NowDep = Annotated[dt.datetime, Depends(get_now)]


async def context_for(
    session: AsyncSession,
    settings: Settings,
    now: dt.datetime,
    *,
    slug: str | None = None,
    business_id: int | None = None,
) -> ToolContext:
    """Load a business and its schedule, or say how to seed one.

    A conversation already under way passes `business_id`, taken from its own
    row — never a slug from the request, so a caller cannot move a live call to
    another business by editing a parameter.
    """
    try:
        return await build_context(
            session,
            slug=slug or settings.business_slug,
            business_id=business_id,
            now=now,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{exc}. Run `uv run python -m app.seed` to load the fixtures.",
        ) from exc


async def tool_context(
    session: SessionDep,
    settings: SettingsDep,
    now: NowDep,
    business: str | None = None,
) -> ToolContext:
    """The business, its schedule and the instant this turn happened."""
    return await context_for(session, settings, now, slug=business)


ToolContextDep = Annotated[ToolContext, Depends(tool_context)]
