"""Choosing the providers, by environment variable.

    STT_PROVIDER=browser|openai|fake
    LLM_PROVIDER=claude|openai|fake
    TTS_PROVIDER=browser|openai|fake

Each stage is chosen independently, so "Claude with server-side speech" or
"OpenAI's model with browser speech" are both one variable away. Model names
come from the environment too, never from code, so trying a different model is
a `.env` edit rather than a commit.

Nothing is constructed until it is asked for, and no client is built until the
first call, so importing this package needs no API key — which is what lets
Phases 1 to 3 run and be tested for nothing.
"""

from __future__ import annotations

from app.config import Settings, get_settings
from app.providers.base import (
    LanguageModel,
    LlmReply,
    Message,
    OpaqueBlock,
    ProviderError,
    Speech,
    SpeechToText,
    TextBlock,
    TextToSpeech,
    TokenUsage,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
    Transcript,
)

__all__ = [
    "LanguageModel",
    "LlmReply",
    "Message",
    "OpaqueBlock",
    "ProviderError",
    "Speech",
    "SpeechToText",
    "TextBlock",
    "TextToSpeech",
    "TokenUsage",
    "ToolResultBlock",
    "ToolSpec",
    "ToolUseBlock",
    "Transcript",
    "build_language_model",
    "build_speech_to_text",
    "build_text_to_speech",
]


def build_speech_to_text(settings: Settings | None = None) -> SpeechToText:
    settings = settings or get_settings()
    choice = settings.stt_provider.strip().lower()
    if choice == "browser":
        from app.providers.browser import BrowserSpeechToText

        return BrowserSpeechToText()
    if choice == "openai":
        from app.providers.openai import OpenAISpeechToText

        return OpenAISpeechToText(settings)
    if choice == "fake":
        from app.providers.fake import FakeSpeechToText

        return FakeSpeechToText()
    raise ProviderError(
        f"unknown STT_PROVIDER {settings.stt_provider!r}: use browser, openai or fake"
    )


def build_text_to_speech(settings: Settings | None = None) -> TextToSpeech:
    settings = settings or get_settings()
    choice = settings.tts_provider.strip().lower()
    if choice == "browser":
        from app.providers.browser import BrowserTextToSpeech

        return BrowserTextToSpeech()
    if choice == "openai":
        from app.providers.openai import OpenAITextToSpeech

        return OpenAITextToSpeech(settings)
    if choice == "fake":
        from app.providers.fake import FakeTextToSpeech

        return FakeTextToSpeech()
    raise ProviderError(
        f"unknown TTS_PROVIDER {settings.tts_provider!r}: use browser, openai or fake"
    )


def build_language_model(settings: Settings | None = None) -> LanguageModel:
    settings = settings or get_settings()
    choice = settings.llm_provider.strip().lower()
    if choice == "claude":
        from app.providers.claude import ClaudeLanguageModel

        return ClaudeLanguageModel(settings)
    if choice == "openai":
        from app.providers.openai import OpenAILanguageModel

        return OpenAILanguageModel(settings)
    if choice == "fake":
        from app.providers.fake import FakeLanguageModel

        return FakeLanguageModel()
    raise ProviderError(
        f"unknown LLM_PROVIDER {settings.llm_provider!r}: use claude, openai or fake"
    )
