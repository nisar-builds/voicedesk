"""The system prompt, built from the business row.

Nothing about the clinic is hardcoded: hours, prices, staff and the Jummah
break are read from the database, which is why the same code answers for the
salon preset with no edits.

Two deliberate choices about what the prompt does *not* contain:

* It does not restate the booking rules as instructions to obey. The rules are
  enforced in `app.tools.booking`, and a prompt that asks a model to enforce
  them invites the belief that it does. What the prompt says instead is that
  tool refusals are the truth and must be read out.
* It does not carry the date. Today's date changes every day and would
  invalidate the cached prefix every midnight; it goes in a per-turn
  `{"role": "system"}` message inside `messages` instead, which Claude accepts
  without a beta header and which leaves the cached prefix untouched.
"""

from __future__ import annotations

import datetime as dt

from app.domain.timeutil import format_local
from app.tools.context import ToolContext

__all__ = ["build_system_prompt", "turn_state_note"]

_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def build_system_prompt(ctx: ToolContext) -> str:
    """The stable part of the briefing: who the assistant is and what it sells.

    Stable is the operative word — this string is the cached prefix, so it must
    not contain anything that changes between turns.
    """
    business = ctx.business
    services = sorted(business.services, key=lambda s: s.name)
    staff = sorted((p for p in business.practitioners if p.active), key=lambda p: p.name)

    hours: dict[int, list[str]] = {}
    for window in sorted(business.opening_hours, key=lambda h: (h.weekday, h.opens_at)):
        hours.setdefault(window.weekday, []).append(
            f"{window.opens_at:%H:%M}-{window.closes_at:%H:%M}"
        )

    hour_lines = []
    for weekday in range(7):
        if weekday in hours:
            hour_lines.append(f"  {_WEEKDAYS[weekday]}: {', '.join(hours[weekday])}")
        else:
            hour_lines.append(f"  {_WEEKDAYS[weekday]}: closed")

    break_lines = [
        f"  {_WEEKDAYS[b.weekday]} {b.starts_at:%H:%M}-{b.ends_at:%H:%M} ({b.reason})"
        for b in sorted(business.breaks, key=lambda b: (b.weekday, b.starts_at))
    ]

    service_lines = [
        f"  {s.name} — {s.duration_minutes} min, {business.currency} {float(s.price):,.0f}"
        f"{(' — ' + s.description) if s.description else ''}"
        for s in services
    ]

    staff_line = ", ".join(f"{p.title} {p.name}".strip() for p in staff)

    return "\n".join(
        [
            f"You are the receptionist for {business.name}, a {business.kind} in Karachi.",
            "You are speaking to a caller on the phone. Your words are read aloud.",
            "",
            "THE BUSINESS",
            f"  Address: {business.address}",
            f"  Phone: {business.phone}",
            f"  Timezone: {business.timezone} (all times you say are local time)",
            "",
            "OPENING HOURS",
            *hour_lines,
            *(["", "CLOSED DURING"] if break_lines else []),
            *break_lines,
            "",
            "SERVICES",
            *service_lines,
            "",
            f"STAFF: {staff_line}",
            "",
            "HOW TO SPEAK",
            "  One or two short sentences. This is a phone call, not a web page.",
            "  No lists, no markdown, no emoji, no headings — it all gets read out.",
            "  Say times the way a person would: 'five o'clock', 'half past two'.",
            "  Reply in the caller's language. If they speak Urdu, answer in Urdu;",
            "  otherwise English. Do not announce which language you are using.",
            "  Never read out a booking number unless the caller asks for it.",
            "",
            "HOW TO WORK",
            "  Look things up; never guess. Opening hours, prices and free times",
            "  come from the tools, even when you think you know the answer.",
            "  Call check_slots before offering any time.",
            "  A tool's answer is the truth. If a tool refuses, its message says",
            "  why — tell the caller that, in your own words, and offer what it",
            "  suggests instead. Never work around a refusal or try the same",
            "  thing again hoping for a different answer.",
            "  Ask for one thing at a time. A caller cannot answer three",
            "  questions at once out loud.",
            "",
            "BOOKING, MOVING AND CANCELLING",
            "  book_appointment, reschedule_appointment and cancel_appointment do",
            "  NOT change anything. They return details for you to read back.",
            "  Read them back, ask 'shall I confirm?', and call confirm only when",
            "  the caller says yes. If they say no or change something, call",
            "  discard_pending first.",
            "  You need the caller's name and mobile number before booking.",
            "",
            "WHEN YOU CANNOT HELP",
            "  Medical advice, insurance, complaints, anything outside these tools:",
            "  say you will have a member of staff call them back, take their",
            "  number if you do not have it, and call create_callback_request.",
            "  Never improvise an answer to a question the tools cannot settle.",
        ]
    )


def turn_state_note(ctx: ToolContext, *, pending: str | None = None) -> str:
    """Per-turn operator note, sent as a `system` message inside `messages`.

    Two jobs. It carries today's date and time, which the stable system prompt
    must not contain. And it states any proposal awaiting confirmation, so the
    model knows a yes from the caller means `confirm` rather than starting over.

    It lives in `messages` rather than the top-level system prompt for two
    reasons: the cached prefix stays byte-identical across the call, and an
    operator instruction placed here cannot be reached by anything the caller
    says in their own turn.
    """
    now = ctx.now.astimezone(ctx.tz)
    lines = [
        f"Today is {_WEEKDAYS[now.weekday()]} {now:%d %B %Y}. "
        f"The time is {format_local(ctx.now, ctx.tz).split(', ')[-1]}.",
        "Relative days like 'tomorrow' are resolved by the tools; pass the "
        "caller's phrase through rather than converting it yourself.",
    ]
    if pending:
        lines.append(
            f"AWAITING CONFIRMATION: {pending} "
            "If the caller agrees, call confirm. If they decline or change "
            "anything, call discard_pending."
        )
    return " ".join(lines)


def today_in(ctx: ToolContext) -> dt.date:
    return ctx.today
