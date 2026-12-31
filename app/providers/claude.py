"""The default language model: Claude, through the official Anthropic SDK.

Written against `anthropic` 2.x. Several things that older Claude code does are
rejected outright by current models, so they are absent here on purpose:

* **No `temperature`, `top_p` or `top_k`.** Removed from the Messages API; any
  of them returns 400. There is no sampling knob to tune.
* **No assistant prefill.** Returns 400. Reply shape is steered from the system
  prompt instead.
* **No `budget_tokens`.** Thinking is adaptive and is controlled with
  `output_config.effort`. On Claude Haiku 5.5 thinking is on by default and
  costs latency on every turn, which a voice call cannot afford, so the effort
  is configurable and defaults to `low`.
* **No `fallbacks`.** Claude Haiku 5.5 has no server-side refusal fallback;
  sending the parameter is not a safe assumption, so a refusal is surfaced to
  the loop, which has its own answer for it.
* **No forced `tool_choice`.** The loop relies on `auto` plus `strict: true` on
  every tool and names the tool it wants in the prompt. Forcing a tool is
  rejected on several current models, and `strict` is the part that actually
  matters: it is what stops a hallucinated argument reaching the booking rules.

Retries are the SDK's own (`max_retries`), which already backs off on 429 and
5xx and honours `retry-after`. Hand-rolling that loop would be worse code and
would ignore the header.
"""

from __future__ import annotations

import datetime as dt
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
    TextBlock,
    TokenUsage,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
)

__all__ = ["ClaudeLanguageModel"]

log = logging.getLogger("voicedesk.claude")

PROVIDER = "claude"

# Reasoning blocks are tied to the model that produced them AND to the
# conversation they appeared in. They are replayed verbatim or not at all.
_THINKING_TYPES = frozenset({"thinking", "redacted_thinking"})


class ClaudeLanguageModel:
    """Claude behind the `LanguageModel` interface.

    Structural, not inherited: `LanguageModel` is a Protocol, and satisfying it
    by shape is the whole point — a test can hand the loop a fake with no
    import relationship to this module at all.
    """

    name = PROVIDER

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self._settings = settings or get_settings()
        self.model = self._settings.claude_model
        self._client = client
        self._warned_about_history = False

    # -- the client ---------------------------------------------------------

    @property
    def client(self) -> Any:
        """Built on first use, so importing this module needs no API key."""
        if self._client is None:
            try:
                from anthropic import AsyncAnthropic
            except ImportError as exc:  # pragma: no cover - declared dependency
                raise ProviderError(f"the anthropic SDK is not installed: {exc}") from exc

            if not self._settings.anthropic_api_key:
                raise ProviderError(
                    "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and "
                    "add a key, or run with LLM_PROVIDER=fake for the scripted model."
                )
            self._client = AsyncAnthropic(
                api_key=self._settings.anthropic_api_key,
                max_retries=self._settings.claude_max_retries,
                timeout=self._settings.claude_timeout_seconds,
            )
        return self._client

    # -- the call -----------------------------------------------------------

    async def reply(
        self,
        *,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        now: dt.datetime | None = None,
    ) -> LlmReply:
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self._settings.claude_max_tokens,
            # The system prompt is the stable prefix: business name, hours,
            # prices and the rules. Caching it means the per-turn cost is
            # mostly the conversation, not the briefing.
            "system": [
                {
                    "type": "text",
                    "text": system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [self._encode_message(m) for m in messages],
            "tools": [self._encode_tool(t) for t in tools],
            "tool_choice": {"type": "auto"},
            "output_config": {"effort": self._settings.claude_effort},
        }

        started = time.perf_counter()
        try:
            response = await self.client.messages.create(**request)
        except Exception as exc:  # noqa: BLE001 - re-raised as ProviderError below
            raise self._as_provider_error(exc) from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        usage = self._usage(response)
        log.info(
            "claude turn model=%s stop=%s in=%d out=%d cache_read=%d latency=%dms cost=$%.6f",
            getattr(response, "model", self.model),
            response.stop_reason,
            usage.input_tokens,
            usage.output_tokens,
            usage.cache_read_tokens,
            latency_ms,
            self._settings.prices.cost_usd(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_tokens,
                cache_write_tokens=usage.cache_write_tokens,
            ),
        )

        # Read the stop reason before the content. A safety classifier can
        # decline the request and still return 200 with nothing usable; so can
        # a schema that the model could not satisfy. Either way the content is
        # not an answer, and the loop needs to know which.
        if response.stop_reason in ("refusal", "schema_enforcement_failed"):
            return LlmReply(
                content=(),
                stop_reason=response.stop_reason,
                usage=usage,
                model=getattr(response, "model", self.model),
                latency_ms=latency_ms,
            )

        return LlmReply(
            content=tuple(self._decode_block(b) for b in response.content),
            stop_reason=response.stop_reason or "end_turn",
            usage=usage,
            model=getattr(response, "model", self.model),
            latency_ms=latency_ms,
        )

    # -- translation --------------------------------------------------------

    def _encode_tool(self, tool: ToolSpec) -> dict[str, Any]:
        return {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.input_schema,
            # The guard that matters: without it a mis-typed or invented
            # argument reaches the booking rules as a string and has to be
            # refused there. With it the model is held to the schema.
            "strict": tool.strict,
        }

    def _encode_message(self, message: Message) -> dict[str, Any]:
        return {"role": message.role, "content": [self._encode_block(b) for b in message.content]}

    def _encode_block(self, block: Block) -> dict[str, Any]:
        if isinstance(block, TextBlock):
            return {"type": "text", "text": block.text}
        if isinstance(block, ToolUseBlock):
            return {
                "type": "tool_use",
                "id": block.id,
                "name": block.name,
                "input": block.arguments,
            }
        if isinstance(block, ToolResultBlock):
            return {
                "type": "tool_result",
                "tool_use_id": block.tool_use_id,
                "content": block.content,
                "is_error": block.is_error,
            }
        if isinstance(block, OpaqueBlock):
            if block.provider != PROVIDER:
                # Another provider's reasoning. Dropping it is correct: Claude
                # cannot read it, and inventing a replacement would edit the
                # history, which is exactly what the preserved-thinking check
                # rejects.
                if not self._warned_about_history:
                    log.info("dropping an opaque block from provider %r", block.provider)
                    self._warned_about_history = True
                return {"type": "text", "text": ""}
            return dict(block.data)
        raise ProviderError(f"cannot send a {type(block).__name__} to Claude")

    def _decode_block(self, block: Any) -> Block:
        kind = getattr(block, "type", None)
        if kind == "text":
            return TextBlock(block.text)
        if kind == "tool_use":
            return ToolUseBlock(id=block.id, name=block.name, arguments=dict(block.input or {}))
        if kind in _THINKING_TYPES:
            # Kept whole, tagged with the provider, and replayed untouched.
            return OpaqueBlock(provider=PROVIDER, data=block.model_dump(exclude_none=True))
        # An unfamiliar block type is kept rather than dropped: dropping it
        # would edit the history on the next turn.
        return OpaqueBlock(provider=PROVIDER, data=_as_dict(block))

    @staticmethod
    def _usage(response: Any) -> TokenUsage:
        usage = getattr(response, "usage", None)
        if usage is None:
            return TokenUsage()
        return TokenUsage(
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
            cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        )

    @staticmethod
    def _as_provider_error(exc: Exception) -> ProviderError:
        """Classify an SDK error by whether trying again could possibly help.

        The SDK has already retried 429 and 5xx with backoff by the time one
        reaches here, so a rate-limit error that survives is worth surfacing
        rather than retrying again in a second loop.
        """
        status = getattr(exc, "status_code", None)
        retryable = status in (408, 409, 429) or (isinstance(status, int) and status >= 500)
        return ProviderError(
            f"Claude request failed ({status or type(exc).__name__}): {exc}",
            retryable=retryable,
        )


def _as_dict(block: Any) -> Any:
    dump = getattr(block, "model_dump", None)
    return dump(exclude_none=True) if callable(dump) else block
