"""The OpenAI swap: server-side speech recognition, synthesis and model.

Optional. Installed with `uv sync --extra openai` and selected per stage:

    STT_PROVIDER=openai LLM_PROVIDER=claude TTS_PROVIDER=openai

Server-side speech is the reason `POST /voice/turn` exists at all. It costs
money per minute of audio and adds a network round trip in each direction, so
it is not the default — but it is the answer when a caller's browser has no
`SpeechRecognition` (which, despite the usual claim, is a smaller set than
"not Chrome": see the README) or when a single server-chosen voice matters
more than latency.

Written against `openai` 3.x, whose audio surface is
`client.audio.transcriptions.create(file=, model=, language=)` and
`client.audio.speech.create(input=, model=, voice=, response_format=)`.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
import time
from typing import Any

from app.config import Settings, get_settings
from app.providers.base import (
    Block,
    LlmReply,
    Message,
    OpaqueBlock,
    ProviderError,
    Speech,
    TextBlock,
    TokenUsage,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Transcript,
)

__all__ = ["OpenAILanguageModel", "OpenAISpeechToText", "OpenAITextToSpeech"]

log = logging.getLogger("voicedesk.openai")

PROVIDER = "openai"

# Extensions the API infers the format from; the browser sends webm or mp4.
_EXTENSIONS = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}


def _client(settings: Settings) -> Any:
    try:
        from openai import AsyncOpenAI
    except ImportError as exc:
        raise ProviderError(
            "the openai package is not installed. Run `uv sync --extra openai`, "
            "or leave STT_PROVIDER and TTS_PROVIDER at their default of 'browser'."
        ) from exc
    if not settings.openai_api_key:
        raise ProviderError("OPENAI_API_KEY is not set, but an OpenAI provider is selected.")
    return AsyncOpenAI(api_key=settings.openai_api_key, max_retries=settings.claude_max_retries)


# ---------------------------------------------------------------------------
# Speech to text
# ---------------------------------------------------------------------------


class OpenAISpeechToText:
    name = PROVIDER
    accepts_audio = True

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self._settings = settings or get_settings()
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = _client(self._settings)
        return self._client

    async def transcribe(
        self, audio: bytes, *, content_type: str, language: str | None = None
    ) -> Transcript:
        if not audio:
            raise ProviderError("no audio to transcribe")

        # The API infers the container from the filename, so the upload is
        # named after the content type the browser actually sent.
        suffix = _EXTENSIONS.get(content_type.split(";")[0].strip().lower(), "webm")
        upload = io.BytesIO(audio)
        upload.name = f"turn.{suffix}"

        started = time.perf_counter()
        try:
            response = await self.client.audio.transcriptions.create(
                file=upload,
                model=self._settings.openai_stt_model,
                **({"language": language} if language else {}),
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"transcription failed: {exc}", retryable=True) from exc

        log.info(
            "openai stt model=%s bytes=%d latency=%dms",
            self._settings.openai_stt_model,
            len(audio),
            int((time.perf_counter() - started) * 1000),
        )
        return Transcript(
            text=(getattr(response, "text", "") or "").strip(),
            language=getattr(response, "language", None) or language,
        )


# ---------------------------------------------------------------------------
# Text to speech
# ---------------------------------------------------------------------------


class OpenAITextToSpeech:
    name = PROVIDER

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self._settings = settings or get_settings()
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = _client(self._settings)
        return self._client

    async def speak(self, text: str, *, language: str | None = None) -> Speech:
        started = time.perf_counter()
        try:
            response = await self.client.audio.speech.create(
                input=text,
                model=self._settings.openai_tts_model,
                voice=self._settings.openai_tts_voice,
                response_format="mp3",
                # Spoken-reply instructions, not content: how to say it, never
                # what to say. The words come from the model and the tools.
                instructions=(
                    "Speak as a warm, unhurried clinic receptionist. "
                    "Read times and phone numbers clearly."
                ),
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"speech synthesis failed: {exc}", retryable=True) from exc

        audio = await _read_audio(response)
        log.info(
            "openai tts model=%s chars=%d bytes=%d latency=%dms",
            self._settings.openai_tts_model,
            len(text),
            len(audio),
            int((time.perf_counter() - started) * 1000),
        )
        return Speech(text=text, audio=audio, content_type="audio/mpeg", spoken_by="server")


async def _read_audio(response: Any) -> bytes:
    for attribute in ("read", "aread"):
        reader = getattr(response, attribute, None)
        if callable(reader):
            result = reader()
            return await result if hasattr(result, "__await__") else result
    content = getattr(response, "content", None)
    if isinstance(content, bytes):
        return content
    raise ProviderError("the speech response carried no audio")


# ---------------------------------------------------------------------------
# Language model
# ---------------------------------------------------------------------------


class OpenAILanguageModel:
    """The LLM swap, for comparing latency and cost against Claude.

    Only the pieces the loop needs: a system prompt, a conversation, tools, and
    tool calls back. Reasoning travels as an `OpaqueBlock` tagged `openai`, so
    Claude will not be handed it and this provider will not be handed Claude's.
    """

    name = PROVIDER

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self._settings = settings or get_settings()
        self.model = self._settings.openai_llm_model
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = _client(self._settings)
        return self._client

    async def reply(
        self,
        *,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        now: dt.datetime | None = None,
    ) -> LlmReply:
        payload = [{"role": "system", "content": system}]
        for message in messages:
            payload.extend(_encode_message(message))

        started = time.perf_counter()
        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=payload,
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": tool.name,
                            "description": tool.description,
                            "parameters": tool.input_schema,
                            "strict": tool.strict,
                        },
                    }
                    for tool in tools
                ],
                max_completion_tokens=self._settings.claude_max_tokens,
            )
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"OpenAI request failed: {exc}", retryable=True) from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        choice = response.choices[0]
        content: list[Block] = []
        if choice.message.content:
            content.append(TextBlock(choice.message.content))
        for call in choice.message.tool_calls or []:
            content.append(
                ToolUseBlock(
                    id=call.id,
                    name=call.function.name,
                    arguments=json.loads(call.function.arguments or "{}"),
                )
            )

        usage = getattr(response, "usage", None)
        return LlmReply(
            content=tuple(content),
            stop_reason="tool_use" if choice.message.tool_calls else "end_turn",
            usage=TokenUsage(
                input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            ),
            model=getattr(response, "model", self.model),
            latency_ms=latency_ms,
        )


def _encode_message(message: Message) -> list[dict[str, Any]]:
    """One of our messages becomes one or more OpenAI messages.

    Tool results are separate `role: "tool"` messages there, rather than blocks
    inside a user turn as they are for Claude — the main reason the loop keeps
    its own message type instead of one provider's wire format.
    """
    if message.role == "system":
        return [{"role": "system", "content": message.plain_text}]

    results = [b for b in message.content if isinstance(b, ToolResultBlock)]
    if results:
        return [
            {"role": "tool", "tool_call_id": r.tool_use_id, "content": r.content} for r in results
        ]

    text = " ".join(b.text for b in message.content if isinstance(b, TextBlock)).strip()
    calls = [b for b in message.content if isinstance(b, ToolUseBlock)]
    if message.role == "assistant" and calls:
        return [
            {
                "role": "assistant",
                "content": text or None,
                "tool_calls": [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                    }
                    for c in calls
                ],
            }
        ]
    if not text and any(isinstance(b, OpaqueBlock) for b in message.content):
        return []
    return [{"role": message.role, "content": text}]
