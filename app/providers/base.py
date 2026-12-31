"""What a speech, language or voice provider must be able to do.

Three interfaces, one per stage of the pipeline, so each stage can be swapped
by an environment variable without the conversation loop knowing which
implementation it is talking to:

    mic -> SpeechToText -> LanguageModel -> tools -> TextToSpeech -> speaker

The message types below are deliberately *not* Anthropic's. The loop keeps its
history in these, and each provider serialises them on the way out and parses
them on the way back, so swapping the model provider does not rewrite the loop.

`OpaqueBlock` is the exception, and the reason the abstraction is honest rather
than leaky: reasoning blocks belong to the model that produced them and have to
be replayed byte-for-byte, so they travel as provider-tagged payloads that only
their own provider will send back.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

__all__ = [
    "Message",
    "OpaqueBlock",
    "ProviderError",
    "Speech",
    "TextBlock",
    "TokenUsage",
    "ToolResultBlock",
    "ToolSpec",
    "ToolUseBlock",
    "Transcript",
    "LanguageModel",
    "LlmReply",
    "SpeechToText",
    "TextToSpeech",
]


class ProviderError(RuntimeError):
    """A provider could not answer. Carries whether retrying might help."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


# ---------------------------------------------------------------------------
# Speech in, speech out
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Transcript:
    """What the caller said."""

    text: str
    # BCP-47 where the provider reports one ("en", "ur"). None means unknown,
    # which is not the same as English: the loop asks the model to match the
    # caller's language from the words themselves.
    language: str | None = None


@dataclass(frozen=True, slots=True)
class Speech:
    """The spoken reply.

    `audio` is empty when the browser will do the speaking — the default path.
    That is not a missing implementation: the text is the deliverable, and
    shipping no bytes is why the default pipeline needs no audio
    infrastructure and no second API key.
    """

    text: str
    audio: bytes = b""
    content_type: str = ""
    # Whose job it is to make a sound. "browser" means the caller's device.
    spoken_by: Literal["browser", "server"] = "browser"

    @property
    def has_audio(self) -> bool:
        return bool(self.audio)


# ---------------------------------------------------------------------------
# Conversation history
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TextBlock:
    text: str


@dataclass(frozen=True, slots=True)
class ToolUseBlock:
    """The model asking for a tool to be run."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolResultBlock:
    """What the tool answered. `content` is already JSON text."""

    tool_use_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class OpaqueBlock:
    """A block only its own provider understands — a reasoning block.

    Replayed verbatim to the provider named in `provider`, and dropped for any
    other. Claude Haiku 5.5 runs the preserved-thinking check, which rejects a
    history whose earlier turns were edited, so these are never rewritten,
    summarised or re-ordered: the conversation is append-only.
    """

    provider: str
    data: Any


Block = TextBlock | ToolUseBlock | ToolResultBlock | OpaqueBlock


@dataclass(frozen=True, slots=True)
class Message:
    """One turn of the wire history.

    The `system` role is for mid-conversation operator notes — today's date,
    a pending confirmation — which Claude accepts inside `messages` without a
    beta header. Putting them here rather than editing the top-level system
    prompt keeps the cached prefix intact and keeps operator instructions out
    of reach of anything the caller says.
    """

    role: Literal["user", "assistant", "system"]
    content: tuple[Block, ...]

    @classmethod
    def text(cls, role: Literal["user", "assistant", "system"], text: str) -> Message:
        return cls(role=role, content=(TextBlock(text),))

    @property
    def plain_text(self) -> str:
        return " ".join(b.text for b in self.content if isinstance(b, TextBlock)).strip()


# ---------------------------------------------------------------------------
# What a model call costs
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cache_read_tokens=self.cache_read_tokens + other.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True, slots=True)
class LlmReply:
    """One model response.

    `stop_reason` is read *before* `content`: a safety classifier can decline a
    request and still return HTTP 200, with `stop_reason: "refusal"` and no
    usable content. Treating that as an ordinary reply would put an empty
    string in the caller's ear.
    """

    content: tuple[Block, ...]
    stop_reason: str
    usage: TokenUsage = field(default_factory=TokenUsage)
    model: str = ""
    latency_ms: int = 0

    @property
    def text(self) -> str:
        return " ".join(b.text for b in self.content if isinstance(b, TextBlock)).strip()

    @property
    def tool_calls(self) -> tuple[ToolUseBlock, ...]:
        return tuple(b for b in self.content if isinstance(b, ToolUseBlock))

    @property
    def refused(self) -> bool:
        return self.stop_reason == "refusal"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool as the model sees it."""

    name: str
    description: str
    input_schema: dict[str, Any]
    # Writes are the ones the gateway gates; the model is not told the
    # difference, because that decision is not the model's to make.
    strict: bool = True


# ---------------------------------------------------------------------------
# The three interfaces
# ---------------------------------------------------------------------------


@runtime_checkable
class SpeechToText(Protocol):
    """Audio in, words out."""

    name: str

    async def transcribe(
        self, audio: bytes, *, content_type: str, language: str | None = None
    ) -> Transcript: ...


@runtime_checkable
class TextToSpeech(Protocol):
    """Words in, a reply the caller can hear out."""

    name: str

    async def speak(self, text: str, *, language: str | None = None) -> Speech: ...


@runtime_checkable
class LanguageModel(Protocol):
    """Words and tools in, words and tool calls out."""

    name: str
    model: str

    async def reply(
        self,
        *,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        now: dt.datetime | None = None,
    ) -> LlmReply: ...
