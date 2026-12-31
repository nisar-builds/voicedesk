"""The provider layer: the interfaces, the fakes and the swap.

No network here, and no API key. Each provider is checked for the shape the
loop depends on, and the Claude provider is driven with a stub client so the
request it builds can be asserted without a model call.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.providers import (
    build_language_model,
    build_speech_to_text,
    build_text_to_speech,
)
from app.providers.base import (
    LanguageModel,
    Message,
    OpaqueBlock,
    ProviderError,
    SpeechToText,
    TextBlock,
    TextToSpeech,
    TokenUsage,
    ToolResultBlock,
    ToolSpec,
)
from app.providers.browser import BrowserSpeechToText, BrowserTextToSpeech
from app.providers.fake import FakeLanguageModel, FakeSpeechToText, FakeTextToSpeech, say, use_tool


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


# ---------------------------------------------------------------------------
# The factory
# ---------------------------------------------------------------------------


def test_the_defaults_need_no_api_key() -> None:
    """Browser speech both ways, Claude in the middle: one key, and only one."""
    base = settings()
    assert base.stt_provider == "browser"
    assert base.tts_provider == "browser"
    assert base.llm_provider == "claude"
    assert isinstance(build_speech_to_text(base), BrowserSpeechToText)
    assert isinstance(build_text_to_speech(base), BrowserTextToSpeech)


def test_building_claude_without_a_key_does_not_raise_until_it_is_used() -> None:
    """Importing and wiring must cost nothing; only a real call needs a key."""
    llm = build_language_model(settings(anthropic_api_key=None))
    assert llm.model == "claude-haiku-5-5"
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        _ = llm.client


def test_each_stage_is_chosen_independently() -> None:
    chosen = settings(stt_provider="fake", llm_provider="fake", tts_provider="fake")
    assert build_speech_to_text(chosen).name == "fake"
    assert build_language_model(chosen).name == "fake"
    assert build_text_to_speech(chosen).name == "fake"


def test_model_names_come_from_the_environment_not_the_code() -> None:
    llm = build_language_model(settings(claude_model="claude-sonnet-5-6"))
    assert llm.model == "claude-sonnet-5-6"


@pytest.mark.parametrize(
    ("field", "builder"),
    [
        ("stt_provider", build_speech_to_text),
        ("tts_provider", build_text_to_speech),
        ("llm_provider", build_language_model),
    ],
)
def test_an_unknown_provider_is_refused_by_name(field: str, builder) -> None:
    with pytest.raises(ProviderError, match="unknown"):
        builder(settings(**{field: "telepathy"}))


# ---------------------------------------------------------------------------
# The interfaces
# ---------------------------------------------------------------------------


def test_every_provider_satisfies_its_protocol() -> None:
    """Structural, not inherited: a fake and a real provider are interchangeable."""
    assert isinstance(FakeSpeechToText(), SpeechToText)
    assert isinstance(BrowserSpeechToText(), SpeechToText)
    assert isinstance(FakeTextToSpeech(), TextToSpeech)
    assert isinstance(BrowserTextToSpeech(), TextToSpeech)
    assert isinstance(FakeLanguageModel(), LanguageModel)

    from app.providers.claude import ClaudeLanguageModel

    assert isinstance(ClaudeLanguageModel(settings()), LanguageModel)


def test_token_usage_adds_up_across_rounds() -> None:
    total = TokenUsage(input_tokens=100, output_tokens=10) + TokenUsage(
        input_tokens=250, output_tokens=25, cache_read_tokens=90
    )
    assert total.input_tokens == 350
    assert total.output_tokens == 35
    assert total.cache_read_tokens == 90


# ---------------------------------------------------------------------------
# Browser providers
# ---------------------------------------------------------------------------


async def test_browser_tts_returns_words_and_no_audio(karachi) -> None:
    """Empty audio is the feature: the browser speaks, so nothing is synthesised."""
    speech = await BrowserTextToSpeech().speak("We're open until seven.")
    assert speech.text == "We're open until seven."
    assert speech.audio == b""
    assert speech.has_audio is False
    assert speech.spoken_by == "browser"


async def test_browser_stt_says_plainly_that_it_takes_no_audio() -> None:
    """A clear refusal beats silently returning nothing from /voice/turn."""
    provider = BrowserSpeechToText()
    assert provider.accepts_audio is False
    with pytest.raises(ProviderError, match="STT_PROVIDER=openai"):
        await provider.transcribe(b"\x00\x01", content_type="audio/webm")


# ---------------------------------------------------------------------------
# The fakes
# ---------------------------------------------------------------------------


async def test_fake_stt_reads_its_lines_in_order() -> None:
    stt = FakeSpeechToText(lines=("hello", "tomorrow at five"))
    assert (await stt.transcribe(b"x", content_type="audio/webm")).text == "hello"
    assert (await stt.transcribe(b"x", content_type="audio/webm")).text == "tomorrow at five"
    # Past the end it repeats the last line rather than failing mid-test.
    assert (await stt.transcribe(b"x", content_type="audio/webm")).text == "tomorrow at five"


async def test_fake_tts_returns_a_real_playable_wav() -> None:
    """Real bytes, not a b'audio' placeholder a browser would choke on."""
    speech = await FakeTextToSpeech().speak("Booked.")
    assert speech.audio.startswith(b"RIFF")
    assert b"WAVE" in speech.audio[:16]
    assert speech.content_type == "audio/wav"
    assert len(speech.audio) > 44  # a header plus actual silence


async def test_fake_llm_serves_its_script_in_order() -> None:
    llm = FakeLanguageModel(
        script=[
            use_tool("check_slots", service="consultation", date="tomorrow"),
            say("Five o'clock or half past?"),
        ]
    )
    first = await llm.reply(system="s", messages=[], tools=[])
    assert first.stop_reason == "tool_use"
    assert first.tool_calls[0].name == "check_slots"
    assert first.tool_calls[0].arguments == {"service": "consultation", "date": "tomorrow"}

    second = await llm.reply(system="s", messages=[], tools=[])
    assert second.stop_reason == "end_turn"
    assert second.text == "Five o'clock or half past?"
    assert second.tool_calls == ()
    assert llm.exhausted


async def test_fake_llm_gives_tool_calls_distinct_ids() -> None:
    """Tool results are matched by id, so two calls must not share one."""
    llm = FakeLanguageModel(
        script=[
            [
                *use_tool("check_slots", service="consultation", date="thursday"),
                *use_tool("check_slots", service="consultation", date="friday"),
            ]
        ]
    )
    reply = await llm.reply(system="s", messages=[], tools=[])
    ids = [c.id for c in reply.tool_calls]
    assert len(ids) == 2
    assert len(set(ids)) == 2


async def test_fake_llm_records_what_it_was_asked() -> None:
    llm = FakeLanguageModel(script=[say("hello")])
    await llm.reply(
        system="You are a receptionist.",
        messages=[Message.text("user", "hi")],
        tools=[ToolSpec("check_slots", "d", {"type": "object"})],
    )
    assert llm.seen[0]["system"].startswith("You are")
    assert llm.seen[0]["tools"] == ["check_slots"]
    assert llm.seen[0]["messages"][0].plain_text == "hi"


async def test_fake_llm_says_so_when_the_script_runs_out() -> None:
    """A clear message beats an IndexError when a test is one turn short."""
    llm = FakeLanguageModel(script=[say("one")])
    await llm.reply(system="s", messages=[], tools=[])
    with pytest.raises(ProviderError, match="ran out of script"):
        await llm.reply(system="s", messages=[], tools=[])


async def test_fake_llm_can_play_a_refusal() -> None:
    """A safety refusal arrives as an ordinary 200, so it needs testing."""
    llm = FakeLanguageModel(script=[say("")], scripted_stop_reason="refusal")
    reply = await llm.reply(system="s", messages=[], tools=[])
    assert reply.refused
    assert reply.text == ""


# ---------------------------------------------------------------------------
# The Claude provider, with a stub client
# ---------------------------------------------------------------------------


class _StubMessages:
    def __init__(self, response) -> None:
        self._response = response
        self.requests: list[dict] = []

    async def create(self, **request):
        self.requests.append(request)
        return self._response


class _StubClient:
    def __init__(self, response) -> None:
        self.messages = _StubMessages(response)


class _Block:
    def __init__(self, **fields) -> None:
        self.__dict__.update(fields)

    def model_dump(self, **_):
        return dict(self.__dict__)


class _Response:
    def __init__(self, content, stop_reason="end_turn", usage=None, model="claude-haiku-5-5"):
        self.content = content
        self.stop_reason = stop_reason
        self.usage = usage
        self.model = model


class _Usage:
    def __init__(self, **fields):
        self.__dict__.update(fields)


def claude_with(response):
    from app.providers.claude import ClaudeLanguageModel

    client = _StubClient(response)
    return ClaudeLanguageModel(settings(anthropic_api_key="test"), client=client), client


async def test_the_request_omits_every_parameter_current_models_reject() -> None:
    """temperature, top_p, top_k, budget_tokens and prefill all return 400."""
    llm, client = claude_with(_Response([_Block(type="text", text="hi")]))
    await llm.reply(system="s", messages=[Message.text("user", "hi")], tools=[])

    sent = client.messages.requests[0]
    for forbidden in ("temperature", "top_p", "top_k", "fallbacks"):
        assert forbidden not in sent, forbidden
    assert "budget_tokens" not in str(sent.get("thinking", {}))


async def test_effort_is_how_thinking_is_controlled() -> None:
    """Thinking is on by default on Haiku 5.5 and costs latency on every turn."""
    llm, client = claude_with(_Response([_Block(type="text", text="hi")]))
    llm._settings = settings(anthropic_api_key="test", claude_effort="low")
    await llm.reply(system="s", messages=[], tools=[])
    assert client.messages.requests[0]["output_config"] == {"effort": "low"}


async def test_tool_choice_is_auto_and_every_tool_is_strict() -> None:
    """Forced tool_choice is rejected on current models; strict is the real guard."""
    llm, client = claude_with(_Response([_Block(type="text", text="hi")]))
    await llm.reply(
        system="s",
        messages=[],
        tools=[ToolSpec("check_slots", "Free times.", {"type": "object"})],
    )
    sent = client.messages.requests[0]
    assert sent["tool_choice"] == {"type": "auto"}
    assert sent["tools"][0]["strict"] is True
    assert sent["tools"][0]["name"] == "check_slots"


async def test_the_system_prompt_is_cached() -> None:
    """It is the stable prefix: hours, prices and rules, identical every turn."""
    llm, client = claude_with(_Response([_Block(type="text", text="hi")]))
    await llm.reply(system="You are a receptionist.", messages=[], tools=[])
    system = client.messages.requests[0]["system"]
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert system[0]["text"] == "You are a receptionist."


async def test_a_refusal_is_reported_rather_than_read_as_an_empty_reply() -> None:
    """HTTP 200 with stop_reason refusal: the content is not an answer."""
    llm, _ = claude_with(_Response([], stop_reason="refusal"))
    reply = await llm.reply(system="s", messages=[], tools=[])
    assert reply.refused
    assert reply.content == ()


async def test_a_failed_schema_is_not_treated_as_a_tool_call() -> None:
    llm, _ = claude_with(
        _Response(
            [_Block(type="tool_use", id="t1", name="book_appointment", input={})],
            stop_reason="schema_enforcement_failed",
        )
    )
    reply = await llm.reply(system="s", messages=[], tools=[])
    assert reply.stop_reason == "schema_enforcement_failed"
    assert reply.tool_calls == (), "none of that turn may be run"


async def test_usage_is_read_including_the_cache_fields() -> None:
    llm, _ = claude_with(
        _Response(
            [_Block(type="text", text="hi")],
            usage=_Usage(
                input_tokens=120,
                output_tokens=30,
                cache_read_input_tokens=1800,
                cache_creation_input_tokens=0,
            ),
        )
    )
    reply = await llm.reply(system="s", messages=[], tools=[])
    assert reply.usage.input_tokens == 120
    assert reply.usage.cache_read_tokens == 1800


async def test_thinking_blocks_come_back_whole_and_go_out_unchanged() -> None:
    """Replayed verbatim: the preserved-thinking check rejects an edited history."""
    thinking = _Block(type="thinking", thinking="...", signature="sig-abc")
    llm, client = claude_with(_Response([thinking, _Block(type="text", text="hi")]))

    reply = await llm.reply(system="s", messages=[], tools=[])
    opaque = [b for b in reply.content if isinstance(b, OpaqueBlock)]
    assert len(opaque) == 1
    assert opaque[0].provider == "claude"
    assert opaque[0].data["signature"] == "sig-abc"

    await llm.reply(
        system="s",
        messages=[Message(role="assistant", content=reply.content)],
        tools=[],
    )
    replayed = client.messages.requests[1]["messages"][0]["content"][0]
    assert replayed == {"type": "thinking", "thinking": "...", "signature": "sig-abc"}


async def test_another_providers_reasoning_is_not_sent_to_claude() -> None:
    """Claude cannot read it, and inventing a replacement would edit the history."""
    llm, client = claude_with(_Response([_Block(type="text", text="hi")]))
    await llm.reply(
        system="s",
        messages=[
            Message(
                role="assistant",
                content=(OpaqueBlock(provider="openai", data={"x": 1}), TextBlock("hi")),
            )
        ],
        tools=[],
    )
    content = client.messages.requests[0]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": ""}
    assert content[1] == {"type": "text", "text": "hi"}


async def test_tool_calls_and_results_survive_the_round_trip() -> None:
    llm, client = claude_with(
        _Response([_Block(type="tool_use", id="t1", name="check_slots", input={"date": "friday"})])
    )
    reply = await llm.reply(system="s", messages=[], tools=[])
    assert reply.tool_calls[0].arguments == {"date": "friday"}

    await llm.reply(
        system="s",
        messages=[
            Message(role="assistant", content=reply.content),
            Message(
                role="user",
                content=(ToolResultBlock(tool_use_id="t1", content='{"ok": true}'),),
            ),
        ],
        tools=[],
    )
    second = client.messages.requests[1]["messages"]
    assert second[0]["content"][0] == {
        "type": "tool_use",
        "id": "t1",
        "name": "check_slots",
        "input": {"date": "friday"},
    }
    assert second[1]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": '{"ok": true}',
        "is_error": False,
    }


async def test_a_mid_conversation_system_message_is_sent_as_a_message() -> None:
    """Per-turn state goes in messages, so the cached prefix stays byte-identical."""
    llm, client = claude_with(_Response([_Block(type="text", text="hi")]))
    await llm.reply(
        system="stable",
        messages=[Message.text("system", "Today is Wednesday."), Message.text("user", "hi")],
        tools=[],
    )
    sent = client.messages.requests[0]
    assert sent["system"][0]["text"] == "stable"
    assert sent["messages"][0]["role"] == "system"
    assert sent["messages"][0]["content"][0]["text"] == "Today is Wednesday."


async def test_a_transport_failure_becomes_a_provider_error() -> None:
    class _Boom:
        class messages:  # noqa: N801
            @staticmethod
            async def create(**_):
                raise RuntimeError("connection reset")

    from app.providers.claude import ClaudeLanguageModel

    llm = ClaudeLanguageModel(settings(anthropic_api_key="test"), client=_Boom())
    with pytest.raises(ProviderError, match="connection reset"):
        await llm.reply(system="s", messages=[], tools=[])


def test_retries_are_the_sdks_own() -> None:
    """The SDK already backs off on 429 and 5xx and honours retry-after."""
    assert settings().claude_max_retries == 3


def test_our_settings_are_namespaced_against_collisions() -> None:
    """A bare CLAUDE_EFFORT in the environment must not change how we run.

    This is not hypothetical: `CLAUDE_EFFORT=high` was already set in the
    development container and silently overrode `.env`, which on a voice call
    means every turn thinks for longer and costs more for no visible reason.
    """
    import os

    previous = os.environ.get("CLAUDE_EFFORT")
    os.environ["CLAUDE_EFFORT"] = "max"
    try:
        assert Settings(_env_file=None).claude_effort == "low"
        os.environ["VOICEDESK_CLAUDE_EFFORT"] = "xhigh"
        try:
            assert Settings(_env_file=None).claude_effort == "xhigh"
        finally:
            del os.environ["VOICEDESK_CLAUDE_EFFORT"]
    finally:
        if previous is None:
            os.environ.pop("CLAUDE_EFFORT", None)
        else:
            os.environ["CLAUDE_EFFORT"] = previous


def test_the_conventional_credential_names_still_work_unprefixed() -> None:
    """Tooling everywhere expects these three bare; both spellings are accepted."""
    import os

    for bare, field in (
        ("ANTHROPIC_API_KEY", "anthropic_api_key"),
        ("OPENAI_API_KEY", "openai_api_key"),
    ):
        previous = os.environ.get(bare)
        os.environ[bare] = "sk-bare"
        try:
            assert getattr(Settings(_env_file=None), field) == "sk-bare"
        finally:
            if previous is None:
                os.environ.pop(bare, None)
            else:
                os.environ[bare] = previous
