"""Application settings.

Every model name and every price comes from the environment, never from a
literal in the call site. `Prices.cost_usd()` is the single place token usage
turns into dollars.

**Our own settings are read from `VOICEDESK_`-prefixed variables.** They used
to be bare — `CLAUDE_EFFORT`, `CLAUDE_MODEL` — until `CLAUDE_EFFORT=high`
turned up already set in the environment and silently overrode `.env`, which on
a voice call means every turn thinks for longer and costs more for no visible
reason. Names that generic belong to whoever set them first. The three
genuinely conventional names stay bare, because tooling everywhere expects
them: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `DATABASE_URL` are each
accepted either with or without the prefix.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _either(name: str) -> AliasChoices:
    """Accept the conventional bare name as well as the prefixed one."""
    return AliasChoices(f"VOICEDESK_{name}", name)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Our knobs are namespaced; see the module docstring for why.
        env_prefix="VOICEDESK_",
        # `model_` is a Pydantic-reserved prefix; our fields avoid it.
        protected_namespaces=(),
    )

    # --- Credentials -------------------------------------------------------
    anthropic_api_key: str | None = Field(
        default=None, validation_alias=_either("ANTHROPIC_API_KEY")
    )
    openai_api_key: str | None = Field(default=None, validation_alias=_either("OPENAI_API_KEY"))

    # --- Database ----------------------------------------------------------
    database_url: str = Field(
        default="postgresql+asyncpg://voicedesk:voicedesk@localhost:5432/voicedesk",
        validation_alias=_either("DATABASE_URL"),
    )

    # --- Provider selection ------------------------------------------------
    stt_provider: str = "browser"
    llm_provider: str = "claude"
    tts_provider: str = "browser"

    # --- Model names -------------------------------------------------------
    claude_model: str = "claude-haiku-5-5"
    # Thinking is on by default on Haiku 5.5 and costs latency on every turn,
    # which a phone call cannot afford. Effort is the control; `budget_tokens`
    # is removed from current models.
    claude_effort: str = "low"
    claude_max_tokens: int = 1024
    # The SDK's own retry: it backs off on 429 and 5xx and honours retry-after,
    # so there is no second retry loop in the provider.
    claude_max_retries: int = Field(default=3, ge=0)
    claude_timeout_seconds: float = Field(default=30.0, gt=0)

    # How many tool round trips one caller turn may take before the loop gives
    # up and offers a callback. A real turn needs one or two; a model stuck in
    # a loop would otherwise bill indefinitely.
    max_tool_rounds: int = Field(default=5, ge=1)

    openai_stt_model: str = "gpt-4o-mini-transcribe"
    openai_tts_model: str = "gpt-4o-mini-tts"
    openai_tts_voice: str = "alloy"
    openai_llm_model: str = "gpt-6-luna"

    # --- Price table (USD per million tokens) ------------------------------
    claude_price_input_per_mtok: float = 0.10
    claude_price_output_per_mtok: float = 0.50
    claude_price_input_per_mtok_long: float = 0.50
    claude_price_output_per_mtok_long: float = 2.50
    claude_long_prompt_threshold_tokens: int = 100_000
    claude_price_cache_read_multiplier: float = 0.1
    claude_price_cache_write_multiplier: float = 1.25

    # --- Business ----------------------------------------------------------
    business_slug: str = "clinic"
    timezone: str = "Asia/Karachi"

    # --- App ---------------------------------------------------------------
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    log_level: str = "INFO"

    # Candidate slot starts are generated on this grid, in minutes.
    slot_granularity_minutes: int = 15
    # Refuse bookings that start sooner than this many minutes from now.
    booking_lead_minutes: int = Field(default=15, ge=0)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def prices(self) -> Prices:
        return Prices(
            input_per_mtok=self.claude_price_input_per_mtok,
            output_per_mtok=self.claude_price_output_per_mtok,
            input_per_mtok_long=self.claude_price_input_per_mtok_long,
            output_per_mtok_long=self.claude_price_output_per_mtok_long,
            long_prompt_threshold_tokens=self.claude_long_prompt_threshold_tokens,
            cache_read_multiplier=self.claude_price_cache_read_multiplier,
            cache_write_multiplier=self.claude_price_cache_write_multiplier,
        )


@dataclass(frozen=True)
class Prices:
    """Token prices for one model, in USD per million tokens.

    Claude Haiku 5.5 bills on two rate cards chosen by *prompt length*: the
    standard pair for prompts of `long_prompt_threshold_tokens` or fewer, and a
    higher pair above it. Which card applies is decided by the total prompt
    size, so it is passed in rather than inferred from the billed tokens alone.
    """

    input_per_mtok: float
    output_per_mtok: float
    input_per_mtok_long: float
    output_per_mtok_long: float
    long_prompt_threshold_tokens: int
    cache_read_multiplier: float
    cache_write_multiplier: float

    def cost_usd(
        self,
        *,
        input_tokens: int,
        output_tokens: int,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> float:
        """Cost of one model call.

        `input_tokens` is the uncached prompt portion, as reported by
        `usage.input_tokens`; cached tokens are billed separately at a
        multiple of the input rate. The rate card is chosen from the whole
        prompt, cached tokens included, because that is what the prompt
        actually measures.
        """
        prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
        long = prompt_tokens > self.long_prompt_threshold_tokens
        in_rate = self.input_per_mtok_long if long else self.input_per_mtok
        out_rate = self.output_per_mtok_long if long else self.output_per_mtok

        per_token = 1_000_000
        return (
            input_tokens * in_rate
            + output_tokens * out_rate
            + cache_read_tokens * in_rate * self.cache_read_multiplier
            + cache_write_tokens * in_rate * self.cache_write_multiplier
        ) / per_token


@lru_cache
def get_settings() -> Settings:
    return Settings()
