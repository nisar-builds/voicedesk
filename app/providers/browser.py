"""The default speech providers: the caller's own browser.

Both stages are deliberately almost empty, and that emptiness is the feature.
On the default path the browser recognises speech with `SpeechRecognition` and
speaks the reply with `SpeechSynthesis`, so VoiceDesk needs no audio pipeline,
no second API key and no per-minute audio cost. `POST /text/turn` receives
words, not sound.

A caveat worth stating plainly, because it is easy to oversell: the words never
reach the VoiceDesk server as audio, but Chrome's `SpeechRecognition` sends the
audio to Google's own recognition service unless the page sets
`processLocally = true`. The honest claim is "no audio reaches this server",
not "the audio never leaves the device". The README says it that way too.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.providers.base import ProviderError, Speech, Transcript

__all__ = ["BrowserSpeechToText", "BrowserTextToSpeech"]


@dataclass(slots=True)
class BrowserSpeechToText:
    """Recognition happens in the browser, so there is nothing to transcribe.

    Kept as a provider rather than a special case so the pipeline has the same
    shape whichever STT is configured: `POST /voice/turn` can check
    `accepts_audio` and tell the caller to send text instead of silently
    returning nothing.
    """

    name: str = "browser"
    accepts_audio: bool = False

    async def transcribe(
        self, audio: bytes, *, content_type: str, language: str | None = None
    ) -> Transcript:
        raise ProviderError(
            "STT_PROVIDER=browser does not accept audio: the browser recognises "
            "speech itself and posts the text to /text/turn. Set STT_PROVIDER=openai "
            "to send audio to the server instead."
        )


@dataclass(slots=True)
class BrowserTextToSpeech:
    """Returns the text and lets the browser speak it.

    `audio` is empty and `spoken_by` is "browser": the endpoint sends the words
    and the page passes them to `SpeechSynthesis`. Nothing is synthesised here,
    so there is no clip to cache, no voice to licence and no latency beyond the
    model's own.
    """

    name: str = "browser"

    async def speak(self, text: str, *, language: str | None = None) -> Speech:
        return Speech(text=text, audio=b"", content_type="", spoken_by="browser")
