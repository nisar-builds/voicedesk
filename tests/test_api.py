"""The HTTP and WebSocket surface.

Every test here runs against the real FastAPI app with the fake providers
behind it: real routing, real validation, real serialisation, no API key and
no cost. What is being checked is the wiring — that a turn reaches the
gateway, that the confirm-before-act contract survives being sent over HTTP,
and that the staff page sees it happen.
"""

from __future__ import annotations

import base64
import datetime as dt

import pytest
from sqlalchemy import func, select

from app.db.models import Booking, CallbackRequest, Conversation, Turn
from app.providers.base import ProviderError
from app.providers.fake import FakeLanguageModel, say, use_tool

# The fixed instant the API fixture pins the clock to is Wednesday 6 January
# 2027, 10:00 Karachi, so "tomorrow" is a Thursday the clinic is open.
TOMORROW_5PM = "2027-01-07T17:00:00+05:00"

# From app/seed.py. Asserted rather than substring-matched so renaming the
# fixture fails loudly here instead of silently weakening the test.
CLINIC_NAME = "Shifa Family Clinic"


async def _open_call(client, business: str = "clinic") -> int:
    response = await client.post("/api/conversations", json={"business": business})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _turn(client, llm, conversation_id: int, text: str, *script) -> dict:
    """Script the model, then say something to it.

    Each positional argument is one whole reply from the model, so
    `use_tool(...), say(...)` scripts two round trips: a tool call, then the
    sentence the caller hears.
    """
    llm.script = list(script)
    llm.seen = []
    # Rewind the script cursor too: without this the second turn of a test
    # starts reading past the end and the loop reports a provider failure.
    llm._turn = 0
    response = await client.post(
        "/text/turn", json={"conversation_id": conversation_id, "text": text}
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Opening a call
# ---------------------------------------------------------------------------


async def test_opening_a_call_describes_the_pipeline(api) -> None:
    """The page is told how this deployment is wired rather than guessing.

    Whether to speak the reply itself or play returned audio is a server-side
    configuration question; feature-detecting it in the browser would get it
    wrong every time the provider changed.
    """
    client, _, _ = api
    response = await client.post("/api/conversations", json={"language": "en"})
    assert response.status_code == 201

    body = response.json()
    assert body["status"] == "active"
    assert body["language"] == "en"
    assert body["llm_provider"] == "fake"
    assert body["model"] == "fake-model"
    assert body["tts_provider"] == "fake"
    assert body["stt_accepts_audio"] is True
    assert body["business"] == "clinic"


async def test_a_call_can_be_opened_against_the_salon(api) -> None:
    client, _, _ = api
    response = await client.post("/api/conversations", json={"business": "salon"})
    assert response.json()["business"] == "salon"


async def test_an_unknown_business_says_how_to_seed_one(api) -> None:
    client, _, _ = api
    response = await client.post("/api/conversations", json={"business": "dentist"})
    assert response.status_code == 404
    assert "app.seed" in response.json()["detail"]


# ---------------------------------------------------------------------------
# A turn
# ---------------------------------------------------------------------------


async def test_a_turn_answers_and_reports_what_it_cost(api) -> None:
    client, llm, _ = api
    call = await _open_call(client)

    body = await _turn(
        client,
        llm,
        call,
        "Do you have a consultation tomorrow evening?",
        use_tool("check_slots", service="a consultation", date="tomorrow evening"),
        say("I have five o'clock. Would that suit?"),
    )

    assert body["caller_text"] == "Do you have a consultation tomorrow evening?"
    assert body["reply_text"] == "I have five o'clock. Would that suit?"
    assert body["awaiting_confirmation"] is False
    assert body["degraded"] is None
    assert body["tool_calls"] == [
        {
            "tool": "check_slots",
            "decision": "executed",
            "ok": True,
            "code": "ok",
            "booking_id": None,
        }
    ]
    # The fake TTS returns a real WAV, so the audio path is exercised too.
    assert body["spoken_by"] == "server"
    assert base64.b64decode(body["reply_audio_base64"]).startswith(b"RIFF")
    assert body["reply_audio_content_type"] == "audio/wav"

    cost = body["cost"]
    assert cost["input_tokens"] > 0
    assert cost["usd"] > 0
    assert cost["total_ms"] >= 0


async def test_the_browser_path_reports_no_speech_to_text_time(api) -> None:
    """Recognition happened in the browser, so none of it is this server's."""
    client, llm, _ = api
    call = await _open_call(client)
    body = await _turn(client, llm, call, "Hello?", say("Hello, how can I help?"))
    assert body["cost"]["stt_ms"] == 0


async def test_confirm_before_act_survives_the_http_boundary(api, session) -> None:
    """The contract end to end: a read-back writes nothing, confirming writes.

    The same property the gateway tests prove in-process, checked again
    through routing, validation and serialisation — the layer where a
    "previewed" could quietly be reported as done.
    """
    client, llm, _ = api
    call = await _open_call(client)

    booked = await session.scalar(
        select(func.count()).select_from(Booking).where(Booking.status == "booked")
    )

    proposal = await _turn(
        client,
        llm,
        call,
        "Book me in for five tomorrow. Ali, 0300 0000099.",
        use_tool(
            "book_appointment",
            customer_name="Ali Demo",
            phone="0300 0000099",
            service="consultation",
            start=TOMORROW_5PM,
        ),
        say("That's a consultation at five tomorrow. Shall I confirm?"),
    )
    assert proposal["awaiting_confirmation"] is True
    assert proposal["tool_calls"][0]["decision"] == "previewed"
    assert proposal["tool_calls"][0]["booking_id"] is None
    assert (
        await session.scalar(
            select(func.count()).select_from(Booking).where(Booking.status == "booked")
        )
        == booked
    ), "a read-back must not write"

    confirmed = await _turn(
        client, llm, call, "Yes please.", use_tool("confirm"), say("You're booked.")
    )
    assert confirmed["awaiting_confirmation"] is False
    assert confirmed["tool_calls"][0]["decision"] == "confirmed"
    booking_id = confirmed["tool_calls"][0]["booking_id"]
    assert booking_id

    booking = await session.get(Booking, booking_id)
    assert booking.status == "booked"


async def test_a_turn_on_an_unknown_conversation_is_a_404(api) -> None:
    client, llm, _ = api
    llm.script = [say("Hello.")]
    response = await client.post("/text/turn", json={"conversation_id": 9999, "text": "Hi"})
    assert response.status_code == 404


async def test_a_turn_after_hanging_up_is_a_409(api) -> None:
    """A call that has ended cannot be continued, only started again."""
    client, llm, _ = api
    call = await _open_call(client)
    assert (await client.post(f"/api/conversations/{call}/end")).status_code == 204

    llm.script = [say("Hello.")]
    response = await client.post("/text/turn", json={"conversation_id": call, "text": "Hi"})
    assert response.status_code == 409
    assert "has ended" in response.json()["detail"]


async def test_hanging_up_drops_anything_awaiting_confirmation(api, session) -> None:
    client, llm, _ = api
    call = await _open_call(client)
    await _turn(
        client,
        llm,
        call,
        "Book five tomorrow, Ali, 0300 0000099.",
        use_tool(
            "book_appointment",
            customer_name="Ali Demo",
            phone="0300 0000099",
            service="consultation",
            start=TOMORROW_5PM,
        ),
        say("Shall I confirm?"),
    )
    await client.post(f"/api/conversations/{call}/end")

    conversation = await session.get(Conversation, call)
    await session.refresh(conversation)
    assert conversation.status == "ended"
    assert conversation.pending_action is None


@pytest.mark.parametrize(
    ("payload", "why"),
    [
        ({"conversation_id": 1}, "text is required"),
        ({"text": "hello"}, "conversation_id is required"),
        ({"conversation_id": 1, "text": ""}, "an empty utterance is not a turn"),
        ({"conversation_id": "x", "text": "hi"}, "conversation_id must be a number"),
    ],
)
async def test_a_malformed_turn_is_rejected_before_the_model(api, payload, why) -> None:
    """Validation happens before anything is billed."""
    client, llm, _ = api
    llm.script = [say("should never be reached")]
    response = await client.post("/text/turn", json=payload)
    assert response.status_code == 422, why
    assert llm.calls == 0, "the model must not be called for a malformed request"


# ---------------------------------------------------------------------------
# When the model or its provider fails
# ---------------------------------------------------------------------------


async def test_a_provider_failure_still_answers_the_caller(api, session) -> None:
    """A 500 would leave the caller listening to silence. A reply does not."""
    client, _, fakes = api
    call = await _open_call(client)
    # The seed ships a couple of open callbacks, so measure the change.
    seeded = await session.scalar(select(func.count()).select_from(CallbackRequest))

    fakes["llm"] = FakeLanguageModel(
        script=[], name="fake", model="fake-model", fail_with=ProviderError("502 upstream")
    )
    from app.main import app

    app.state.providers = fakes

    response = await client.post(
        "/text/turn", json={"conversation_id": call, "text": "Are you there?"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["degraded"].startswith("provider_error")
    assert body["reply_text"], "the caller is owed something to hear"
    # Nothing is known about this caller, so no callback is promised.
    assert "call you back" not in body["reply_text"]
    assert await session.scalar(select(func.count()).select_from(CallbackRequest)) == seeded


async def test_a_known_caller_gets_a_real_callback_when_it_fails(api, session) -> None:
    client, llm, fakes = api
    call = await _open_call(client)

    await _turn(
        client,
        llm,
        call,
        "What have I got booked? 0300 0000001.",
        use_tool("list_my_appointments", phone="0300 0000001"),
        say("Here's what I have."),
    )

    fakes["llm"] = FakeLanguageModel(
        script=[], name="fake", model="fake-model", fail_with=ProviderError("502 upstream")
    )
    from app.main import app

    app.state.providers = fakes

    response = await client.post(
        "/text/turn", json={"conversation_id": call, "text": "Book me for Thursday."}
    )
    body = response.json()
    assert "call you back" in body["reply_text"]

    callback = await session.scalar(select(CallbackRequest).order_by(CallbackRequest.id.desc()))
    assert callback is not None
    assert callback.phone == "03000000001"
    assert callback.status == "open"


# ---------------------------------------------------------------------------
# The audio endpoint
# ---------------------------------------------------------------------------


async def test_voice_turn_transcribes_and_answers(api) -> None:
    client, llm, fakes = api
    call = await _open_call(client)
    fakes["stt"].lines = ("Do you have anything tomorrow evening?",)
    llm.script = [say("Five o'clock is free.")]

    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"not really audio", "audio/webm")},
    )
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["caller_text"] == "Do you have anything tomorrow evening?"
    assert body["reply_text"] == "Five o'clock is free."
    # Transcription happened on the server this time, so its time is counted.
    assert body["cost"]["stt_ms"] >= 0
    assert body["cost"]["total_ms"] >= body["cost"]["stt_ms"]


async def test_voice_turn_explains_itself_on_the_browser_path(api) -> None:
    """The default STT cannot take audio, and the error says what to do.

    Accepting the upload and transcribing nothing would look to the caller
    exactly like being ignored.
    """
    client, _, fakes = api
    call = await _open_call(client)

    from app.main import app
    from app.providers.browser import BrowserSpeechToText

    fakes["stt"] = BrowserSpeechToText()
    app.state.providers = fakes

    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"audio", "audio/webm")},
    )
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "/text/turn" in detail
    assert "VOICEDESK_STT_PROVIDER=openai" in detail


async def test_empty_audio_is_rejected(api) -> None:
    client, _, _ = api
    call = await _open_call(client)
    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"", "audio/webm")},
    )
    assert response.status_code == 400


async def test_silence_is_not_sent_to_the_model(api) -> None:
    """A recording with nothing in it should not cost a model call."""
    client, llm, fakes = api
    call = await _open_call(client)
    fakes["stt"].lines = ("   ",)

    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"silence", "audio/webm")},
    )
    assert response.status_code == 422
    assert llm.calls == 0


# ---------------------------------------------------------------------------
# The staff page
# ---------------------------------------------------------------------------


async def test_the_overview_shows_the_day_and_what_it_cost(api, session) -> None:
    client, llm, _ = api
    call = await _open_call(client)
    await _turn(
        client,
        llm,
        call,
        "Hello?",
        say("Hello, how can I help?"),
    )

    response = await client.get("/api/staff/overview")
    assert response.status_code == 200
    body = response.json()

    assert body["business"] == CLINIC_NAME
    assert body["today"] == "2027-01-06"
    assert body["turns_today"] >= 1
    assert body["cost_usd_today"] > 0
    assert body["average_total_ms"] is not None

    # The seed loads two weeks of bookings, so today has some.
    assert body["today_bookings"], "the seeded diary should not be empty"
    first = body["today_bookings"][0]
    assert set(first) >= {"id", "when", "service", "practitioner", "customer_name", "phone"}
    assert all(b["day"] == "2027-01-06" for b in body["today_bookings"])
    assert all(b["day"] == "2027-01-07" for b in body["tomorrow_bookings"])

    conversation = next(c for c in body["conversations"] if c["id"] == call)
    assert conversation["status"] == "active"
    assert [t["role"] for t in conversation["turns"]] == ["caller", "assistant"]
    assert conversation["turns"][0]["text"] == "Hello?"


async def test_a_booking_made_by_voice_appears_on_the_overview(api, session) -> None:
    """The point of the whole thing: the staff page shows what the caller did."""
    client, llm, _ = api
    call = await _open_call(client)

    await _turn(
        client,
        llm,
        call,
        "Five tomorrow please, Ali Demo, 0300 0000099.",
        use_tool(
            "book_appointment",
            customer_name="Ali Demo",
            phone="0300 0000099",
            service="consultation",
            start=TOMORROW_5PM,
        ),
        say("Shall I confirm?"),
    )
    await _turn(client, llm, call, "Yes.", use_tool("confirm"), say("Booked."))

    body = (await client.get("/api/staff/overview")).json()
    mine = [b for b in body["tomorrow_bookings"] if b["customer_name"] == "Ali Demo"]
    assert len(mine) == 1
    assert mine[0]["when"] == "5:00 pm"
    assert mine[0]["service"] == "Consultation"


async def test_the_overview_is_scoped_to_one_business(api) -> None:
    client, _, _ = api
    clinic = (await client.get("/api/staff/overview?business=clinic")).json()
    salon = (await client.get("/api/staff/overview?business=salon")).json()
    assert clinic["business"] == CLINIC_NAME
    assert salon["business"] != clinic["business"]
    clinic_ids = {b["id"] for b in clinic["today_bookings"]}
    salon_ids = {b["id"] for b in salon["today_bookings"]}
    assert not (clinic_ids & salon_ids), "one clinic must not see another's diary"


async def test_a_callback_reaches_the_overview(api) -> None:
    client, llm, _ = api
    call = await _open_call(client)
    await _turn(
        client,
        llm,
        call,
        "Do you take my insurance?",
        use_tool(
            "create_callback_request",
            phone="0300 0000099",
            reason="Asked about insurance cover.",
            customer_name="Ali Demo",
        ),
        say("I'll have someone call you back."),
    )

    body = (await client.get("/api/staff/overview")).json()
    assert any("insurance" in c["reason"] for c in body["callbacks"])


# ---------------------------------------------------------------------------
# The live feed
# ---------------------------------------------------------------------------


async def test_the_staff_socket_receives_a_turn_as_it_happens(api) -> None:
    """A turn posted on one connection shows up on the socket on another."""
    from app.realtime import hub

    client, llm, _ = api
    call = await _open_call(client)

    async with hub.subscribe() as queue:
        await _turn(
            client,
            llm,
            call,
            "Five tomorrow, Ali Demo, 0300 0000099.",
            use_tool(
                "book_appointment",
                customer_name="Ali Demo",
                phone="0300 0000099",
                service="consultation",
                start=TOMORROW_5PM,
            ),
            say("Shall I confirm?"),
        )
        await _turn(client, llm, call, "Yes.", use_tool("confirm"), say("Booked."))

        events = []
        while not queue.empty():
            events.append(queue.get_nowait())

    kinds = [e["event"] for e in events]
    assert kinds.count("turn") == 2
    assert "booking.changed" in kinds

    turn = next(e for e in events if e["event"] == "turn")
    assert turn["data"]["conversation_id"] == call
    assert turn["data"]["caller_text"].startswith("Five tomorrow")
    assert turn["data"]["total_ms"] >= 0
    assert "cost_usd" in turn["data"]

    booking = next(e for e in events if e["event"] == "booking.changed")
    assert booking["data"]["decision"] == "confirmed"
    assert booking["data"]["booking_id"]


async def test_a_preview_does_not_claim_a_booking_changed(api) -> None:
    """Nothing was written, so nothing is announced as written."""
    from app.realtime import hub

    client, llm, _ = api
    call = await _open_call(client)

    async with hub.subscribe() as queue:
        await _turn(
            client,
            llm,
            call,
            "Five tomorrow, Ali Demo, 0300 0000099.",
            use_tool(
                "book_appointment",
                customer_name="Ali Demo",
                phone="0300 0000099",
                service="consultation",
                start=TOMORROW_5PM,
            ),
            say("Shall I confirm?"),
        )
        events = []
        while not queue.empty():
            events.append(queue.get_nowait())

    assert [e["event"] for e in events] == ["turn"]
    assert events[0]["data"]["awaiting_confirmation"] is True


async def test_the_socket_sends_a_greeting_and_can_be_closed(api) -> None:
    """The handshake, over a real WebSocket connection."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client, client.websocket_connect("/ws/staff") as socket:
        hello = socket.receive_json()
        assert hello["event"] == "connected"
        assert hello["data"]["subscribers"] >= 1


async def test_a_slow_staff_page_cannot_hold_up_a_call(api) -> None:
    """Publishing never waits. A page that stopped reading is dropped from it.

    A staff page is a spectator; a caller is on the phone. If the queue filled
    and `publish` blocked, one stuck browser tab would stall every turn.
    """
    from app.realtime import QUEUE_LIMIT, hub

    client, llm, _ = api
    call = await _open_call(client)

    async with hub.subscribe() as queue:
        for _ in range(QUEUE_LIMIT + 5):
            hub.publish("filler", {})
        assert queue.qsize() == QUEUE_LIMIT

        body = await _turn(client, llm, call, "Still there?", say("Yes, I'm here."))
        assert body["reply_text"] == "Yes, I'm here."


# ---------------------------------------------------------------------------
# Latency and cost are recorded per turn
# ---------------------------------------------------------------------------


async def test_every_turn_is_written_to_the_transcript_with_its_cost(api, session) -> None:
    client, llm, _ = api
    call = await _open_call(client)
    await _turn(client, llm, call, "Hello?", say("Hello."))
    await _turn(client, llm, call, "Thanks, bye.", say("Goodbye."))

    turns = (
        await session.scalars(select(Turn).where(Turn.conversation_id == call).order_by(Turn.index))
    ).all()
    assert [t.role for t in turns] == ["caller", "assistant", "caller", "assistant"]
    assert [t.text for t in turns] == ["Hello?", "Hello.", "Thanks, bye.", "Goodbye."]

    assistant = [t for t in turns if t.role == "assistant"]
    assert all(float(t.cost_usd) > 0 for t in assistant)
    assert all(t.total_ms is not None for t in assistant)
    # The caller's own words cost nothing to produce.
    assert all(float(t.cost_usd) == 0 for t in turns if t.role == "caller")


async def test_server_side_recognition_time_lands_on_the_turn(api, session) -> None:
    """`/voice/turn` measures the stage the loop cannot see."""
    client, llm, fakes = api
    call = await _open_call(client)
    fakes["stt"].lines = ("Hello there.",)
    llm.script = [say("Hello.")]

    await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"audio", "audio/webm")},
    )

    turn = await session.scalar(
        select(Turn)
        .where(Turn.conversation_id == call, Turn.role == "assistant")
        .order_by(Turn.index.desc())
    )
    await session.refresh(turn)
    assert turn.stt_ms is not None
    assert turn.total_ms >= turn.stt_ms


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


async def test_health_still_answers(api) -> None:
    client, _, _ = api
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_health_actually_checks_the_database(api) -> None:
    """It reports on the database, not just on itself."""
    client, _, _ = api
    assert (await client.get("/health")).json()["database"] == "ok"


async def test_health_fails_when_the_database_is_unreachable(api, monkeypatch) -> None:
    """503, not 200.

    A health check that only proves the web server is listening reports
    healthy while every real request fails with a 500 — so the container stays
    in the load balancer after its database has gone away.
    """
    from sqlalchemy.ext.asyncio import AsyncSession

    async def refuse(*args, **kwargs):
        raise OSError("Connection refused")

    monkeypatch.setattr(AsyncSession, "execute", refuse)

    client, _, _ = api
    response = await client.get("/health")
    assert response.status_code == 503
    assert "database unreachable" in response.json()["detail"]


def test_the_fixed_clock_matches_the_date_the_tests_assert_on() -> None:
    """Guards the constant above against a drifting conftest."""
    from tests.conftest import KARACHI, NOW

    assert NOW.astimezone(KARACHI).date() == dt.date(2027, 1, 6)
    assert dt.datetime.fromisoformat(TOMORROW_5PM).astimezone(KARACHI).strftime("%A") == "Thursday"


# ---------------------------------------------------------------------------
# Retries and backoff on 429 / 5xx
# ---------------------------------------------------------------------------


async def test_the_retry_policy_reaches_the_real_client() -> None:
    """Backoff is the SDK's, and it has to actually be configured.

    The Anthropic SDK retries 408, 409, 429 and 5xx with exponential backoff
    and jitter, and obeys `retry-after` when the API sends one. Wrapping a
    client that already retries would multiply the wait a caller sits
    through, and a hand-rolled loop would ignore that header — so the only
    thing worth testing here is that the settings arrive.
    """
    from app.config import Settings
    from app.providers.claude import ClaudeLanguageModel

    provider = ClaudeLanguageModel(
        Settings(
            _env_file=None,
            anthropic_api_key="sk-test-not-a-real-key",
            claude_max_retries=4,
            claude_timeout_seconds=12.5,
        )
    )
    client = provider.client
    assert client.max_retries == 4
    assert client.timeout == 12.5


async def test_an_exhausted_retry_is_reported_as_retryable(api) -> None:
    """When transcription is down, say so in a way a client can act on.

    503 with `Retry-After` for something that may recover, 502 for something
    that will not. A browser that retries a permanent failure just leaves the
    caller waiting in silence.
    """
    client, _, fakes = api
    call = await _open_call(client)

    class DownSpeechToText:
        name = "openai"
        accepts_audio = True

        async def transcribe(self, audio, *, content_type, language=None):
            raise ProviderError("429 after 3 retries", retryable=True)

    from app.main import app

    fakes["stt"] = DownSpeechToText()
    app.state.providers = fakes

    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"audio", "audio/webm")},
    )
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert "temporarily unavailable" in response.json()["detail"]


async def test_a_permanent_provider_failure_is_a_502(api) -> None:
    client, _, fakes = api
    call = await _open_call(client)

    class BrokenSpeechToText:
        name = "openai"
        accepts_audio = True

        async def transcribe(self, audio, *, content_type, language=None):
            raise ProviderError("unsupported audio format", retryable=False)

    from app.main import app

    fakes["stt"] = BrokenSpeechToText()
    app.state.providers = fakes

    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"audio", "audio/webm")},
    )
    assert response.status_code == 502
    assert "retry-after" not in response.headers


async def test_oversized_audio_is_refused_before_the_provider(api) -> None:
    client, _, fakes = api
    call = await _open_call(client)
    from app.api.turns import MAX_AUDIO_BYTES

    response = await client.post(
        "/voice/turn",
        data={"conversation_id": str(call)},
        files={"audio": ("turn.webm", b"x" * (MAX_AUDIO_BYTES + 1), "audio/webm")},
    )
    assert response.status_code == 413
    assert fakes["stt"].calls == [], "nothing should reach the provider"
