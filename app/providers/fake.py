"""Providers for tests. No network, no API key, no cost.

The whole point of the provider interfaces is that the conversation loop can be
driven end to end without a model: a fake STT hands over fixed words, a fake
LLM reads from a script, and a fake TTS returns a short silent clip. Every
booking rule, the confirm-before-act gateway and the audit log are therefore
tested against a model that behaves exactly as the test says it does —
including badly.
"""

from __future__ import annotations

import datetime as dt
import itertools
import struct
from dataclasses import dataclass, field
from typing import Any

from app.providers.base import (
    Block,
    LlmReply,
    Message,
    ProviderError,
    Speech,
    TextBlock,
    TokenUsage,
    ToolSpec,
    ToolUseBlock,
    Transcript,
)

__all__ = ["FakeLanguageModel", "FakeSpeechToText", "FakeTextToSpeech", "say", "use_tool"]


# ---------------------------------------------------------------------------
# Speech to text
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class FakeSpeechToText:
    """Returns the lines it was given, one per call."""

    lines: tuple[str, ...] = ()
    language: str | None = "en"
    name: str = "fake"
    calls: list[tuple[int, str]] = field(default_factory=list)
    _next: int = 0

    async def transcribe(
        self, audio: bytes, *, content_type: str, language: str | None = None
    ) -> Transcript:
        self.calls.append((len(audio), content_type))
        if not self.lines:
            return Transcript(text="", language=language or self.language)
        line = self.lines[min(self._next, len(self.lines) - 1)]
        self._next += 1
        return Transcript(text=line, language=language or self.language)


# ---------------------------------------------------------------------------
# Text to speech
# ---------------------------------------------------------------------------


def _silent_wav(milliseconds: int = 120, sample_rate: int = 8000) -> bytes:
    """A real, playable WAV header followed by silence.

    Real bytes rather than a `b"audio"` placeholder, so a test can assert the
    reply is something a browser would actually accept.
    """
    frames = (sample_rate * milliseconds) // 1000
    data = b"\x00\x00" * frames
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(data))
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )


@dataclass(slots=True)
class FakeTextToSpeech:
    """Returns a short silent clip, and remembers what it was asked to say."""

    name: str = "fake"
    spoken: list[str] = field(default_factory=list)

    async def speak(self, text: str, *, language: str | None = None) -> Speech:
        self.spoken.append(text)
        return Speech(
            text=text,
            audio=_silent_wav(),
            content_type="audio/wav",
            spoken_by="server",
        )


# ---------------------------------------------------------------------------
# The language model
# ---------------------------------------------------------------------------


def say(text: str) -> list[Block]:
    """A scripted turn that only speaks."""
    return [TextBlock(text)]


def use_tool(name: str, /, **arguments: Any) -> list[Block]:
    """A scripted turn that calls one tool.

    The id is filled in by the fake when the turn is served, so a script can be
    written without inventing ids that have to match the tool results.
    """
    return [ToolUseBlock(id="", name=name, arguments=arguments)]


@dataclass(slots=True)
class FakeLanguageModel:
    """Serves scripted turns in order, and records what it was asked.

    A script is a list of turns; each turn is a list of blocks, usually built
    with `say(...)` or `use_tool(...)`. A turn may mix them — a sentence and a
    tool call together — which is what a real model often does.

    `scripted_stop_reason` and `fail_with` exist so the awkward paths can be
    tested too: a safety refusal that arrives as a normal 200, or a provider
    that is simply down.
    """

    script: list[list[Block]] = field(default_factory=list)
    name: str = "fake"
    model: str = "fake-model"
    usage: TokenUsage = field(
        default_factory=lambda: TokenUsage(input_tokens=1200, output_tokens=40)
    )
    scripted_stop_reason: str | None = None
    fail_with: Exception | None = None
    # Every call it received, so a test can assert on the prompt and the tools.
    seen: list[dict[str, Any]] = field(default_factory=list)
    _turn: int = 0
    _ids: Any = field(default_factory=lambda: itertools.count(1))

    @property
    def calls(self) -> int:
        return len(self.seen)

    @property
    def exhausted(self) -> bool:
        return self._turn >= len(self.script)

    async def reply(
        self,
        *,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        now: dt.datetime | None = None,
    ) -> LlmReply:
        self.seen.append(
            {
                "system": system,
                "messages": list(messages),
                "tools": [t.name for t in tools],
            }
        )
        if self.fail_with is not None:
            raise self.fail_with

        if self._turn >= len(self.script):
            raise ProviderError(
                f"FakeLanguageModel ran out of script after {self._turn} turns. "
                f"The loop asked for one more reply than the test provided."
            )
        blocks = self.script[self._turn]
        self._turn += 1

        filled: list[Block] = []
        for block in blocks:
            if isinstance(block, ToolUseBlock) and not block.id:
                filled.append(
                    ToolUseBlock(
                        id=f"toolu_fake_{next(self._ids)}",
                        name=block.name,
                        arguments=block.arguments,
                    )
                )
            else:
                filled.append(block)

        stop = self.scripted_stop_reason or (
            "tool_use" if any(isinstance(b, ToolUseBlock) for b in filled) else "end_turn"
        )
        return LlmReply(
            content=tuple(filled),
            stop_reason=stop,
            usage=self.usage,
            model=self.model,
            latency_ms=0,
        )
