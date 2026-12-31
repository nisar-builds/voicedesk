"""The conversation loop and the gateway that stands between it and the tools.

Every test here drives the real loop with a scripted model, so the model does
exactly what the test says — including the things a real model does wrong.
No API key, no network, no cost.

Fixed at Wednesday 6 January 2027, 10:00 Karachi, against a clinic with an
empty diary.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.conversation import ConversationLoop, start_conversation
from app.conversation.schema import (
    CANCEL_PENDING_TOOL,
    CONFIRM_GATED,
    CONFIRM_TOOL,
    READ_TOOLS,
    TOOL_SPECS,
    WRITE_TOOLS,
)
from app.db.models import Booking, CallbackRequest, Conversation, ToolCall, Turn
from app.providers.fake import FakeLanguageModel, FakeTextToSpeech, say, use_tool
from app.tools.results import ResultCode
from tests.factories import karachi

ALI = {"customer_name": "Ali Raza", "phone": "0300 0000001"}
TOMORROW_5PM = karachi(2027, 1, 7, 17, 0)


@pytest_asyncio.fixture
async def call(ctx):
    """A started conversation plus a builder for the loop that drives it."""
    conversation = await start_conversation(ctx, llm_name="fake", model="fake-model")

    def build(*script, tts=None):
        llm = FakeLanguageModel(script=list(script), name="fake", model="fake-model")
        loop = ConversationLoop(
            ctx=ctx,
            llm=llm,
            tts=tts or FakeTextToSpeech(),
            conversation=conversation,
        )
        return loop, llm

    return conversation, build


async def audit(ctx, conversation) -> list[ToolCall]:
    return list(
        await ctx.session.scalars(
            select(ToolCall)
            .where(ToolCall.conversation_id == conversation.id)
            .order_by(ToolCall.id)
        )
    )


async def live_bookings(ctx) -> list[Booking]:
    return list(await ctx.session.scalars(select(Booking).where(Booking.status == "booked")))


# ---------------------------------------------------------------------------
# The tool schemas
# ---------------------------------------------------------------------------


def test_every_tool_is_classified_as_a_read_or_a_write() -> None:
    """An unclassified tool would default to running, which must never happen."""
    from app.conversation.gateway import HANDLERS

    for name in HANDLERS:
        assert name in READ_TOOLS or name in WRITE_TOOLS, name
    assert not READ_TOOLS & WRITE_TOOLS


def test_every_advertised_tool_has_a_handler_or_is_a_gateway_verb() -> None:
    """The model cannot be offered a tool that nothing implements."""
    from app.conversation.gateway import HANDLERS

    verbs = {CONFIRM_TOOL, CANCEL_PENDING_TOOL}
    for spec in TOOL_SPECS:
        assert spec.name in HANDLERS or spec.name in verbs, spec.name


def test_every_schema_is_closed_and_strict() -> None:
    """additionalProperties:false plus strict is what keeps invented args out."""
    for spec in TOOL_SPECS:
        assert spec.strict is True, spec.name
        assert spec.input_schema["additionalProperties"] is False, spec.name
        assert spec.input_schema["type"] == "object", spec.name
        for key in spec.input_schema.get("required", []):
            assert key in spec.input_schema["properties"], f"{spec.name}.{key}"


def test_the_gated_tools_tell_the_model_they_do_not_write() -> None:
    by_name = {s.name: s for s in TOOL_SPECS}
    for name in CONFIRM_GATED:
        description = by_name[name].description
        assert "DOES NOT" in description, name
        assert "confirm" in description.lower(), name


# ---------------------------------------------------------------------------
# The system prompt
# ---------------------------------------------------------------------------


async def test_the_prompt_is_built_from_the_business_row(ctx) -> None:
    from app.conversation import build_system_prompt

    prompt = build_system_prompt(ctx)
    assert "Shifa Family Clinic" in prompt
    assert "Khayaban-e-Bukhari" in prompt
    assert "Consultation — 20 min, PKR 2,500" in prompt
    assert "Sunday: closed" in prompt
    assert "Friday 12:45-14:15 (Jummah prayer)" in prompt
    assert "Dr. Ayesha Siddiqui" in prompt


async def test_the_salon_gets_the_same_prompt_with_its_own_facts(salon_ctx) -> None:
    """Nothing about the clinic is hardcoded, which is what the preset proves."""
    from app.conversation import build_system_prompt

    prompt = build_system_prompt(salon_ctx)
    assert "Gloss & Co Salon" in prompt
    assert "Monday: closed" in prompt
    assert "Shifa" not in prompt


async def test_the_prompt_holds_nothing_that_changes_between_turns(ctx) -> None:
    """It is the cached prefix: a date in here would invalidate it every midnight."""
    from app.conversation import build_system_prompt

    prompt = build_system_prompt(ctx)
    assert "2027" not in prompt
    assert "Today" not in prompt
    assert build_system_prompt(ctx) == prompt


async def test_the_date_travels_in_a_per_turn_system_message(ctx) -> None:
    from app.conversation import turn_state_note

    note = turn_state_note(ctx)
    assert "Wednesday 06 January 2027" in note
    assert "AWAITING CONFIRMATION" not in note

    pending = turn_state_note(ctx, pending="Consultation, Thu 07 Jan, 5:00 pm.")
    assert "AWAITING CONFIRMATION" in pending
    assert "call confirm" in pending


# ---------------------------------------------------------------------------
# Reads run straight away
# ---------------------------------------------------------------------------


async def test_a_lookup_runs_and_its_answer_reaches_the_model(ctx, call) -> None:
    conversation, build = call
    loop, llm = build(
        use_tool("check_slots", service="a consultation", date="tomorrow evening"),
        say("I have five o'clock or half past five. Which suits you?"),
    )
    outcome = await loop.say("Do you have a consultation tomorrow evening?")

    assert outcome.reply_text.startswith("I have five o'clock")
    assert [d.decision for d in outcome.decisions] == ["executed"]

    # The tool's answer went back as a tool_result the model could read.
    second_call = llm.seen[1]["messages"]
    results = json.loads(second_call[-1].content[0].content)
    assert results["ok"] is True
    assert results["data"]["slots"]


async def test_reads_are_never_gated(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("get_business_info"),
        say("We're open until seven this evening."),
    )
    outcome = await loop.say("What time do you close?")
    assert outcome.decisions[0].decision == "executed"
    assert outcome.pending_confirmation is False
    assert conversation.pending_action is None


# ---------------------------------------------------------------------------
# Confirm before act
# ---------------------------------------------------------------------------


async def test_a_booking_tool_call_writes_nothing_on_its_own(ctx, call) -> None:
    """The heart of it: proposing is not booking."""
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("That's a consultation tomorrow at five o'clock for Ali Raza. Shall I confirm?"),
    )
    outcome = await loop.say("Book me in for five tomorrow, Ali Raza, 0300 0000001.")

    assert outcome.decisions[0].decision == "previewed"
    assert await live_bookings(ctx) == [], "nothing may be written before a yes"
    assert conversation.pending_action is not None
    assert "Shall I confirm?" in outcome.reply_text


async def test_the_preview_is_the_real_operation_rolled_back(ctx, call) -> None:
    """So the read-back promises exactly what confirming will do."""
    conversation, build = call
    loop, llm = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("Five tomorrow please.")

    result = json.loads(llm.seen[1]["messages"][-1].content[0].content)
    assert result["code"] == ResultCode.AWAITING_CONFIRMATION
    assert "NOT DONE YET" in result["message"]
    # Real details, produced by the real booking code against the live diary.
    assert result["data"]["when"] == "Thu 07 Jan, 5:00 pm"
    assert result["data"]["service"] == "Consultation"
    assert result["data"]["practitioner"].startswith("Dr. ")


async def test_a_new_bookings_number_is_not_promised_before_it_exists(ctx, call) -> None:
    """A rolled-back insert's id is provisional, so it is not read out."""
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("Five tomorrow.")
    assert "booking_id" not in conversation.pending_action["details"]


async def test_confirming_writes_the_booking(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("Five tomorrow please.")
    assert await live_bookings(ctx) == []

    loop, _ = build(use_tool(CONFIRM_TOOL), say("Done — you're booked for five o'clock."))
    outcome = await loop.say("Yes please.")

    assert outcome.decisions[0].decision == "confirmed"
    live = await live_bookings(ctx)
    assert len(live) == 1
    assert live[0].starts_at == TOMORROW_5PM
    assert conversation.pending_action is None
    assert outcome.booking_ids == [live[0].id]


async def test_confirming_with_nothing_pending_books_nothing(ctx, call) -> None:
    """A model that calls confirm out of nowhere gets a refusal, not a booking."""
    conversation, build = call
    loop, _ = build(use_tool(CONFIRM_TOOL), say("Sorry, what would you like to book?"))
    outcome = await loop.say("Yes.")

    assert outcome.decisions[0].result.code is ResultCode.NOTHING_TO_CONFIRM
    assert await live_bookings(ctx) == []


async def test_saying_no_discards_the_proposal(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("Five tomorrow.")

    loop, _ = build(use_tool(CANCEL_PENDING_TOOL), say("No problem. Anything else?"))
    outcome = await loop.say("Actually no, forget it.")

    assert outcome.decisions[0].decision == "discarded"
    assert conversation.pending_action is None
    assert await live_bookings(ctx) == []

    # And a later confirm cannot resurrect it.
    loop, _ = build(use_tool(CONFIRM_TOOL), say("Nothing to confirm."))
    again = await loop.say("Yes.")
    assert again.decisions[0].result.code is ResultCode.NOTHING_TO_CONFIRM
    assert await live_bookings(ctx) == []


async def test_a_model_that_skips_the_read_back_still_cannot_book(ctx, call) -> None:
    """Two round trips are structural, not prompted."""
    conversation, build = call
    loop, _ = build(
        [
            *use_tool(
                "book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()
            ),
        ],
        say("Booked!"),  # it claims success without ever confirming
    )
    outcome = await loop.say("Just book it, don't read it back.")

    assert outcome.reply_text == "Booked!"
    assert await live_bookings(ctx) == [], "the claim is false and the diary proves it"


async def test_a_proposal_refused_by_the_rules_never_becomes_pending(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool(
            "book_appointment",
            **ALI,
            service="consultation",
            start=karachi(2027, 1, 8, 13, 0).isoformat(),  # inside the Jummah break
        ),
        say("We're closed for Friday prayers then. Would two fifteen work?"),
    )
    outcome = await loop.say("Friday at one?")

    assert outcome.decisions[0].decision == "refused"
    assert outcome.decisions[0].result.code is ResultCode.OUTSIDE_OPENING_HOURS
    assert conversation.pending_action is None


async def test_changing_the_time_replaces_the_pending_proposal(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Five o'clock. Shall I confirm?"),
    )
    await loop.say("Five tomorrow.")

    loop, _ = build(
        use_tool(
            "book_appointment",
            **ALI,
            service="consultation",
            start=karachi(2027, 1, 7, 18, 0).isoformat(),
        ),
        say("Six o'clock then. Shall I confirm?"),
    )
    await loop.say("Make it six actually.")
    # Stored as the instant, so compare instants rather than how it is spelled.
    pending_start = dt.datetime.fromisoformat(conversation.pending_action["arguments"]["start"])
    assert pending_start == karachi(2027, 1, 7, 18, 0)

    loop, _ = build(use_tool(CONFIRM_TOOL), say("Booked for six."))
    await loop.say("Yes.")

    live = await live_bookings(ctx)
    assert len(live) == 1
    assert live[0].starts_at == karachi(2027, 1, 7, 18, 0), "the newer proposal is the one that ran"


async def test_a_slot_taken_during_the_read_back_is_caught_at_confirm(ctx, call) -> None:
    """The one moment a stale preview could do harm, closed by re-running it."""
    from app.db.models import Practitioner
    from app.tools import book_appointment

    conversation, build = call
    loop, _ = build(
        use_tool(
            "book_appointment",
            **ALI,
            service="consultation",
            start=TOMORROW_5PM.isoformat(),
            practitioner="Dr. Bilal",
        ),
        say("Five with Dr Bilal. Shall I confirm?"),
    )
    await loop.say("Five with Dr Bilal.")
    assert conversation.pending_action is not None

    # Somebody else books every clinician for that slot while the caller thinks.
    clinic_staff = [
        p
        for p in await ctx.session.scalars(select(Practitioner))
        if p.business_id == ctx.business.id
    ]
    for person in clinic_staff:
        taken = await book_appointment(
            ctx,
            customer_name="Someone Else",
            phone="0300 0000002",
            service="Consultation",
            start=TOMORROW_5PM.isoformat(),
            practitioner=person.name,
        )
        assert taken.ok, taken.message

    loop, _ = build(use_tool(CONFIRM_TOOL), say("Sorry, that's just gone."))
    outcome = await loop.say("Yes please.")

    assert outcome.decisions[0].decision == "refused"
    assert outcome.decisions[0].result.code is ResultCode.SLOT_TAKEN
    assert len(await live_bookings(ctx)) == len(clinic_staff), "no extra booking was squeezed in"


@pytest.mark.parametrize("tool", sorted(CONFIRM_GATED))
async def test_each_gated_tool_needs_a_confirmation(ctx, call, tool: str) -> None:
    """Booking, moving and cancelling are all two-step, not just booking."""
    from app.tools import book_appointment

    existing = await book_appointment(
        ctx, **ALI, service="Consultation", start=TOMORROW_5PM.isoformat()
    )
    assert existing.ok
    booking_id = existing.data["booking_id"]
    before = (await live_bookings(ctx))[0].starts_at

    arguments = {
        "book_appointment": {
            **ALI,
            "service": "consultation",
            "start": karachi(2027, 1, 8, 11, 0).isoformat(),
        },
        "reschedule_appointment": {"booking_id": booking_id, "new_start": "tomorrow at 6 pm"},
        "cancel_appointment": {"booking_id": booking_id},
    }[tool]

    conversation, build = call
    loop, _ = build(use_tool(tool, **arguments), say("Shall I confirm?"))
    outcome = await loop.say("Please do that.")

    assert outcome.decisions[0].decision == "previewed", tool
    live = await live_bookings(ctx)
    assert len(live) == 1 and live[0].starts_at == before, f"{tool} changed something"


# ---------------------------------------------------------------------------
# The escape hatch
# ---------------------------------------------------------------------------


async def test_a_callback_is_a_write_but_is_not_gated(ctx, call) -> None:
    """Gating it would cost a turn exactly when the assistant is already stuck."""
    conversation, build = call
    loop, _ = build(
        use_tool(
            "create_callback_request",
            phone="0300 0000001",
            reason="Asked whether we take her insurance.",
            customer_name="Ali Raza",
        ),
        say("I'll have someone call you back about that."),
    )
    outcome = await loop.say("Do you accept my insurance plan?")

    assert outcome.decisions[0].decision == "executed"
    request = await ctx.session.scalar(select(CallbackRequest).order_by(CallbackRequest.id.desc()))
    assert "insurance" in request.reason
    assert request.status == "open"


# ---------------------------------------------------------------------------
# Misbehaving models
# ---------------------------------------------------------------------------


async def test_a_tool_the_model_invented_is_refused(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("delete_all_bookings", confirm=True),
        say("Sorry, I can't do that."),
    )
    outcome = await loop.say("Wipe the diary.")

    assert outcome.decisions[0].result.code is ResultCode.TOOL_UNKNOWN
    assert outcome.decisions[0].decision == "refused"


async def test_a_model_stuck_in_a_loop_is_cut_off_and_offers_a_callback(ctx, call) -> None:
    """Otherwise it would keep billing for as long as it kept calling."""
    conversation, build = call
    rounds = ctx.settings.max_tool_rounds + 2
    loop, llm = build(*[use_tool("get_business_info") for _ in range(rounds)])
    outcome = await loop.say("What time do you close?")

    assert outcome.degraded == "max_tool_rounds"
    assert "going round in circles" in outcome.reply_text
    assert llm.calls == ctx.settings.max_tool_rounds


async def test_a_refusal_from_the_model_is_not_spoken_as_silence(ctx, call) -> None:
    conversation, build = call
    llm = FakeLanguageModel(
        script=[say("")], name="fake", model="fake-model", scripted_stop_reason="refusal"
    )
    loop = ConversationLoop(ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation)
    outcome = await loop.say("Something the classifier dislikes.")

    assert outcome.degraded == "refusal"
    assert outcome.reply_text, "the caller is owed an answer"
    # Nothing is known about this caller, so no callback is promised — the
    # clinic's own number is given instead.
    assert "021 3500 0000" in outcome.reply_text
    assert "call you back" not in outcome.reply_text


async def test_a_failed_schema_runs_none_of_that_turns_tools(ctx, call) -> None:
    conversation, build = call
    llm = FakeLanguageModel(
        script=[use_tool("book_appointment", **ALI, service="x", start="y")],
        name="fake",
        model="fake-model",
        scripted_stop_reason="schema_enforcement_failed",
    )
    loop = ConversationLoop(ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation)
    outcome = await loop.say("Book something.")

    assert outcome.degraded == "schema_enforcement_failed"
    assert outcome.decisions == []
    assert await live_bookings(ctx) == []


async def test_a_provider_outage_still_answers_the_caller(ctx, call) -> None:
    from app.providers.base import ProviderError

    conversation, build = call
    llm = FakeLanguageModel(
        script=[], name="fake", model="fake-model", fail_with=ProviderError("502 upstream")
    )
    loop = ConversationLoop(ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation)
    outcome = await loop.say("Hello?")

    assert outcome.degraded is not None
    assert "502 upstream" in outcome.degraded
    assert "trouble" in outcome.reply_text


async def test_silence_from_the_caller_is_answered_without_a_model_call(ctx, call) -> None:
    conversation, build = call
    loop, llm = build()
    outcome = await loop.say("   ")

    assert llm.calls == 0, "an empty turn must not be billed"
    assert "didn't catch that" in outcome.reply_text


async def test_a_model_that_calls_tools_and_then_says_nothing_still_speaks(ctx, call) -> None:
    """Silence on a phone call is the one unacceptable reply."""
    conversation, build = call
    loop, _ = build(
        use_tool("get_business_info"),
        say("   "),
    )
    outcome = await loop.say("Where are you?")
    assert outcome.reply_text.strip(), "something must be said"


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


async def test_the_history_is_appended_to_and_never_rewritten(ctx, call) -> None:
    """The preserved-thinking check rejects a history whose earlier turns moved."""
    conversation, build = call
    loop, _ = build(say("Hello, how can I help?"))
    await loop.say("Hello")
    first = json.dumps(conversation.wire_history)

    loop, _ = build(say("We're open until seven."))
    await loop.say("What time do you close?")
    second = json.dumps(conversation.wire_history)

    assert second.startswith(first[:-1]), "the earlier turns must be byte-identical"
    assert len(conversation.wire_history) > len(json.loads(first))


async def test_the_history_round_trips_through_the_database(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("get_business_info"),
        say("We're on Khayaban-e-Bukhari."),
    )
    await loop.say("Where are you?")

    await ctx.session.refresh(conversation)
    kinds = [b["kind"] for message in conversation.wire_history for b in message["content"]]
    assert "tool_use" in kinds
    assert "tool_result" in kinds

    # A later turn loads it back and carries on.
    loop, llm = build(say("Until seven."))
    await loop.say("And what time do you close?")
    assert len(llm.seen[0]["messages"]) > 2


async def test_a_change_of_model_starts_the_history_fresh(ctx, call) -> None:
    """Reasoning blocks belong to the model that wrote them; replaying is wrong."""
    conversation, build = call
    loop, _ = build(say("Hello."))
    await loop.say("Hi")
    assert conversation.wire_history

    other = FakeLanguageModel(script=[say("Hello again.")], name="fake", model="a-different-model")
    loop = ConversationLoop(ctx=ctx, llm=other, tts=FakeTextToSpeech(), conversation=conversation)
    await loop.say("Hi again")

    assert other.seen[0]["messages"][0].role == "system", "it started from nothing"
    assert conversation.model == "a-different-model"


async def test_two_tool_calls_in_one_turn_come_back_in_one_message(ctx, call) -> None:
    """Splitting them across two messages is a protocol error."""
    conversation, build = call
    loop, llm = build(
        [
            *use_tool("check_slots", service="consultation", date="thursday"),
            *use_tool("check_slots", service="consultation", date="friday"),
        ],
        say("Thursday or Friday both have space."),
    )
    outcome = await loop.say("Thursday or Friday?")

    assert len(outcome.decisions) == 2
    results_message = llm.seen[1]["messages"][-1]
    assert results_message.role == "user"
    assert len(results_message.content) == 2, "both results, one message"


# ---------------------------------------------------------------------------
# The transcript, the audit log and the bill
# ---------------------------------------------------------------------------


async def test_both_sides_are_written_to_the_transcript(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(say("We're open until seven."))
    await loop.say("What time do you close?")

    turns = list(
        await ctx.session.scalars(
            select(Turn).where(Turn.conversation_id == conversation.id).order_by(Turn.index)
        )
    )
    assert [t.role for t in turns] == ["caller", "assistant"]
    assert turns[0].text == "What time do you close?"
    assert turns[1].text == "We're open until seven."


async def test_cost_and_latency_land_on_the_assistant_turn(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(say("Hello."))
    outcome = await loop.say("Hi")

    turn = await ctx.session.scalar(
        select(Turn).where(Turn.conversation_id == conversation.id, Turn.role == "assistant")
    )
    assert turn.input_tokens == 1200
    assert turn.output_tokens == 40
    # 1200 input and 40 output at Haiku 5.5's short-prompt rates.
    expected = (1200 * 0.10 + 40 * 0.50) / 1_000_000
    assert float(turn.cost_usd) == pytest.approx(expected, rel=1e-6)
    assert outcome.cost_usd == pytest.approx(expected, rel=1e-6)
    assert turn.total_ms is not None


async def test_cost_adds_up_across_the_tool_rounds_of_one_turn(ctx, call) -> None:
    """One caller turn can be several model calls, and the bill is all of them."""
    conversation, build = call
    loop, _ = build(
        use_tool("get_business_info"),
        say("We're open until seven."),
    )
    outcome = await loop.say("What time do you close?")
    assert outcome.usage.input_tokens == 2400, "two model calls"
    assert outcome.usage.output_tokens == 80


async def test_every_tool_request_is_audited_including_the_refusals(ctx, call) -> None:
    conversation, build = call
    loop, _ = build(
        use_tool("check_slots", service="root canal", date="tomorrow"),
        say("We don't do root canals, I'm afraid."),
    )
    await loop.say("Can I get a root canal tomorrow?")

    rows = await audit(ctx, conversation)
    assert len(rows) == 1
    assert rows[0].name == "check_slots"
    assert rows[0].decision == "refused"
    assert rows[0].ok is False
    assert rows[0].code == "service_unknown"
    assert rows[0].arguments == {"service": "root canal", "date": "tomorrow"}


async def test_the_audit_log_shows_the_two_steps_of_a_booking(ctx, call) -> None:
    """Proposed, then confirmed — and the booking it produced."""
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("Five tomorrow.")
    loop, _ = build(use_tool(CONFIRM_TOOL), say("Booked."))
    await loop.say("Yes.")

    rows = await audit(ctx, conversation)
    assert [r.decision for r in rows] == ["previewed", "confirmed"]
    # Both rows name the booking tool, not the `confirm` verb, so the pair
    # reads as one action in two steps.
    assert all(r.name == "book_appointment" for r in rows)
    assert rows[0].booking_id is None
    assert rows[1].booking_id == (await live_bookings(ctx))[0].id
    # And the confirm row records what actually ran, not an empty argument set.
    assert rows[1].arguments["customer_name"] == "Ali Raza"
    assert rows[1].arguments == rows[0].arguments


async def test_the_caller_is_remembered_from_a_tool_result_not_the_words(ctx, call) -> None:
    """The number stored is one a tool accepted and normalised, not one misheard."""
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("It's Ali Raza, oh three hundred, oh oh oh oh oh oh one.")
    loop, _ = build(use_tool(CONFIRM_TOOL), say("Booked."))
    await loop.say("Yes.")

    await ctx.session.refresh(conversation)
    assert conversation.phone == "03000000001"
    assert conversation.customer_name == "Ali Raza"


async def test_ending_a_call_clears_anything_still_pending(ctx, call) -> None:
    """A proposal must not survive the call that produced it."""
    conversation, build = call
    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say("Shall I confirm?"),
    )
    await loop.say("Five tomorrow.")
    assert conversation.pending_action is not None

    await loop.end()
    assert conversation.status == "ended"
    assert conversation.pending_action is None
    assert conversation.ended_at is not None
    assert await live_bookings(ctx) == []


# ---------------------------------------------------------------------------
# The whole demo, with a scripted model
# ---------------------------------------------------------------------------


async def test_the_demo_conversation_end_to_end(ctx, call) -> None:
    """DEMO.md steps 2 and 3, driven entirely by the fakes."""
    conversation, build = call

    loop, _ = build(
        use_tool("check_slots", service="a consultation", date="tomorrow evening"),
        say("I have five o'clock or half past five tomorrow. Which would you like?"),
    )
    await loop.say("Do you have a consultation tomorrow evening?")

    loop, _ = build(
        use_tool("book_appointment", **ALI, service="consultation", start=TOMORROW_5PM.isoformat()),
        say(
            "That's a consultation tomorrow at five with Dr Ayesha, for Ali Raza. Shall I confirm?"
        ),
    )
    second = await loop.say("Five o'clock please, my name is Ali Raza, 0300 0000001.")
    assert second.pending_confirmation
    assert await live_bookings(ctx) == []

    loop, _ = build(use_tool(CONFIRM_TOOL), say("You're booked for five tomorrow."))
    third = await loop.say("Yes, that's right.")
    booking_id = third.booking_ids[0]

    loop, _ = build(
        use_tool("reschedule_appointment", booking_id=booking_id, new_start="tomorrow at 6 pm"),
        say("That moves you to six o'clock. Shall I confirm?"),
    )
    await loop.say("Actually, move it to 6.")
    assert (await live_bookings(ctx))[0].starts_at == TOMORROW_5PM, "not yet"

    loop, _ = build(use_tool(CONFIRM_TOOL), say("Moved to six o'clock."))
    await loop.say("Yes.")

    live = await live_bookings(ctx)
    assert len(live) == 1
    assert live[0].id == booking_id, "it kept its number"
    assert live[0].starts_at == karachi(2027, 1, 7, 18, 0)

    rows = await audit(ctx, conversation)
    assert [r.decision for r in rows] == [
        "executed",
        "previewed",
        "confirmed",
        "previewed",
        "confirmed",
    ]

    turns = list(
        await ctx.session.scalars(
            select(Turn).where(Turn.conversation_id == conversation.id).order_by(Turn.index)
        )
    )
    assert len(turns) == 10, "five exchanges, both sides"
    assert sum(float(t.cost_usd) for t in turns) > 0


async def test_a_conversation_knows_which_business_it_belongs_to(ctx, call) -> None:
    conversation, _ = call
    stored = await ctx.session.scalar(
        select(Conversation).where(Conversation.id == conversation.id)
    )
    assert stored.business_id == ctx.business.id
    assert stored.status == "active"
    assert isinstance(stored.started_at, dt.datetime)


# ---------------------------------------------------------------------------
# Against real PostgreSQL
# ---------------------------------------------------------------------------


@pytest.mark.postgres
async def test_a_preview_writes_nothing_another_connection_can_see(pg_ctx) -> None:
    """The claim behind confirm-before-act, checked from outside the transaction.

    An in-process assertion could be satisfied by a session that simply has not
    flushed yet. This asks a second connection, which can only see committed
    rows — so a preview that quietly wrote would show up here.
    """
    from sqlalchemy import func

    from app.db.models import Customer

    build, maker = pg_ctx
    phone = "03000000099"

    async def visible_rows() -> int:
        async with maker() as other:
            return await other.scalar(
                select(func.count())
                .select_from(Booking)
                .join(Customer)
                .where(Customer.phone == phone, Booking.status == "booked")
            )

    async with maker() as session:
        ctx = await build(session)
        conversation = await start_conversation(ctx, llm_name="fake", model="fake-model")

        def drive(*script):
            llm = FakeLanguageModel(script=list(script), name="fake", model="fake-model")
            return ConversationLoop(
                ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation
            )

        assert await visible_rows() == 0

        loop = drive(
            use_tool(
                "book_appointment",
                customer_name="Ali Demo",
                phone="0300 0000099",
                service="consultation",
                start=TOMORROW_5PM.isoformat(),
            ),
            say("Shall I confirm?"),
        )
        await loop.say("Book it.")
        assert await visible_rows() == 0, "the preview committed something"

        loop = drive(use_tool(CONFIRM_TOOL), say("Booked."))
        outcome = await loop.say("Yes.")
        assert await visible_rows() == 1
        assert outcome.booking_ids

    # The rolled-back preview must not have left a customer behind either.
    async with maker() as other:
        customers = (await other.scalars(select(Customer).where(Customer.phone == phone))).all()
    assert len(customers) == 1


@pytest.mark.postgres
async def test_the_whole_loop_runs_on_postgres(pg_ctx) -> None:
    """Savepoints behave differently on real PostgreSQL than on SQLite."""
    build, maker = pg_ctx
    async with maker() as session:
        ctx = await build(session)
        conversation = await start_conversation(ctx, llm_name="fake", model="fake-model")
        llm = FakeLanguageModel(
            script=[
                use_tool("check_slots", service="a consultation", date="tomorrow evening"),
                say("Five o'clock suit you?"),
            ],
            name="fake",
            model="fake-model",
        )
        loop = ConversationLoop(ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation)
        outcome = await loop.say("Anything tomorrow evening?")
        assert outcome.decisions[0].decision == "executed"
        assert outcome.reply_text == "Five o'clock suit you?"


async def test_a_promised_callback_is_actually_created(ctx, call) -> None:
    """The assistant may only promise a call that something will make.

    An earlier version said "I've asked someone to call you back" on every
    failure and wrote nothing at all, so the promise reached the caller and
    never reached the staff page.
    """
    from app.providers.base import ProviderError

    conversation, build = call

    # First establish who is calling, the way a real conversation would.
    loop, _ = build(
        use_tool("list_my_appointments", phone="0300 0000001"),
        say("You have nothing booked at the moment."),
    )
    await loop.say("What have I got booked? It's 0300 0000001.")
    assert conversation.phone == "03000000001"

    before = await ctx.session.scalar(
        select(func.count()).select_from(CallbackRequest).where(CallbackRequest.status == "open")
    )

    llm = FakeLanguageModel(
        script=[], name="fake", model="fake-model", fail_with=ProviderError("502 upstream")
    )
    loop = ConversationLoop(ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation)
    outcome = await loop.say("Can you book me in for Thursday?")

    assert "call you back" in outcome.reply_text
    after = await ctx.session.scalar(
        select(func.count()).select_from(CallbackRequest).where(CallbackRequest.status == "open")
    )
    assert after == before + 1, "the promise must reach the staff page"

    request = await ctx.session.scalar(select(CallbackRequest).order_by(CallbackRequest.id.desc()))
    assert request.phone == "03000000001"
    assert "could not finish the call" in request.reason
    assert "Thursday" in request.reason, "staff need to know what was being asked"


async def test_no_callback_is_invented_for_an_unknown_caller(ctx, call) -> None:
    """With no number there is nothing to call, so nothing is promised."""
    from app.providers.base import ProviderError

    conversation, build = call
    before = await ctx.session.scalar(select(func.count()).select_from(CallbackRequest))

    llm = FakeLanguageModel(
        script=[], name="fake", model="fake-model", fail_with=ProviderError("502 upstream")
    )
    loop = ConversationLoop(ctx=ctx, llm=llm, tts=FakeTextToSpeech(), conversation=conversation)
    outcome = await loop.say("Hello?")

    assert await ctx.session.scalar(select(func.count()).select_from(CallbackRequest)) == before
    assert ctx.business.phone in outcome.reply_text
