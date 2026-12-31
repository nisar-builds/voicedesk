"""Make real Claude calls and report what they cost.

Everything up to now has run against the fake providers: no key, no network,
no spend. This script is the first thing in the project that talks to the real
API, which is why it is a script you run deliberately rather than part of the
test suite.

    uv run python scripts/first_real_call.py

It drives the HTTP API in process — the same endpoints the React caller page
will post to in Phase 5 — against your real database, with the real model and
the browser text-to-speech (so nothing is spent on audio). It prints a
per-stage latency and cost table, which is what the README's measured table in
Phase 6 is for.

What it spends: six or seven turns on claude-haiku-5-5, a few thousand input
tokens each. At $0.10 / $0.50 per million that is well under a cent in total.
It prints a running total and stops at a ceiling you can set with --budget.

What it writes: one conversation, and — if the model gets that far — one
booking for "Test Caller" on 0300 0000099 in whichever business you point it
at. Use a scratch database, or delete the row afterwards; it is fake data
either way.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

TURNS: list[str] = [
    "Hi, do you have a consultation free tomorrow evening?",
    "Five o'clock is good. My name is Test Caller, my number is 0300 0000099.",
    "Yes, that's right, please book it.",
    "Actually, could you move it an hour later?",
    "Yes please.",
    "Aur aap kitne baje tak khule hain?",  # Urdu: and until what time are you open?
]


async def main(args: argparse.Namespace) -> int:
    if not os.environ.get("ANTHROPIC_API_KEY") and not os.environ.get(
        "VOICEDESK_ANTHROPIC_API_KEY"
    ):
        print(
            "No ANTHROPIC_API_KEY found.\n\n"
            "  export ANTHROPIC_API_KEY=sk-ant-...\n\n"
            "or put it in .env, which is gitignored. Note that our own settings "
            "take a VOICEDESK_ prefix, but the three conventional credential "
            "names are read with or without it.",
            file=sys.stderr,
        )
        return 2

    # Imported here so the key check above runs before anything loads config.
    from asgi_lifespan import LifespanManager
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import select

    from app.config import get_settings
    from app.db.models import ToolCall
    from app.db.session import dispose_engine, get_sessionmaker
    from app.main import app

    settings = get_settings()
    if settings.llm_provider != "claude":
        print(
            f"VOICEDESK_LLM_PROVIDER is '{settings.llm_provider}', so this would not "
            "call the real API. Set it to 'claude'.",
            file=sys.stderr,
        )
        return 2

    print(f"\n  model     : {settings.claude_model}")
    print(f"  effort    : {settings.claude_effort}")
    print(f"  business  : {args.business}")
    print(f"  budget    : ${args.budget:.4f}")
    print(f"  turns     : {len(TURNS)}")
    if not args.yes:
        answer = input("\n  This spends real money. Continue? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("  Nothing was sent.")
            return 1

    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://real", timeout=120) as client:
            opened = await client.post("/api/conversations", json={"business": args.business})
            if opened.status_code != 201:
                print(f"\n  could not open a call: {opened.status_code} {opened.text}")
                return 1
            call = opened.json()["id"]
            print(f"\n  call #{call} on {opened.json()['business']}\n")
            print(
                f"  {'turn':<4} {'stt':>5} {'llm':>7} {'tts':>5} {'total':>7} "
                f"{'in':>7} {'out':>6} {'cost':>10}"
            )
            print(
                f"  {'-' * 4} {'-' * 5} {'-' * 7} {'-' * 5} {'-' * 7} "
                f"{'-' * 7} {'-' * 6} {'-' * 10}"
            )

            total = 0.0
            rows: list[dict] = []
            for number, said in enumerate(TURNS, start=1):
                response = await client.post(
                    "/text/turn", json={"conversation_id": call, "text": said}
                )
                if response.status_code != 200:
                    print(f"\n  turn {number} failed: {response.status_code} {response.text}")
                    break

                body = response.json()
                cost = body["cost"]
                total += cost["usd"]
                rows.append(cost)
                print(
                    f"  {number:<4} {cost['stt_ms']:>5} {cost['llm_ms']:>7} {cost['tts_ms']:>5} "
                    f"{cost['total_ms']:>7} {cost['input_tokens']:>7} "
                    f"{cost['output_tokens']:>6} ${cost['usd']:>9.6f}"
                )
                print(f"       caller    : {said}")
                print(f"       assistant : {body['reply_text']}")
                if body["tool_calls"]:
                    for tool in body["tool_calls"]:
                        print(
                            f"       [{tool['tool']}:{tool['decision']}] "
                            f"ok={tool['ok']} {tool['code']}"
                            + (f" booking={tool['booking_id']}" if tool["booking_id"] else "")
                        )
                if body["awaiting_confirmation"]:
                    print("       (waiting for the caller to confirm)")
                if body["degraded"]:
                    print(f"       !! degraded: {body['degraded']}")
                print()

                # Stop on something no further turn can get past. Watching the
                # same 401 six times tells you nothing the first one did not,
                # and a wrong key is the likeliest reason this script fails.
                fatal = next(
                    (
                        word
                        for word in ("401", "403", "authentication_error", "permission_error")
                        if word in (body["degraded"] or "")
                    ),
                    None,
                )
                if fatal:
                    print(f"  Stopping: {fatal} will not fix itself. Check the key.")
                    break

                if total >= args.budget:
                    print(f"  Stopping: ${total:.6f} reached the budget.")
                    break

            await client.post(f"/api/conversations/{call}/end")

    if rows:
        print(f"  {len(rows)} turns, ${total:.6f} in total, ${total / len(rows):.6f} a turn")
        print(
            f"  average latency: {sum(r['total_ms'] for r in rows) // len(rows)} ms "
            f"(llm {sum(r['llm_ms'] for r in rows) // len(rows)} ms)"
        )
        cached = sum(r["cache_read_tokens"] for r in rows)
        if cached:
            print(f"  {cached} input tokens were served from the prompt cache")
        else:
            print(
                "  nothing was served from the prompt cache — worth looking into, "
                "the system prompt is marked cacheable"
            )

    async with get_sessionmaker()() as session:
        audit = (
            await session.scalars(
                select(ToolCall).where(ToolCall.conversation_id == call).order_by(ToolCall.id)
            )
        ).all()
        if audit:
            print("\n  audit log")
            for row in audit:
                print(
                    f"    {row.decision:<10} {row.name:<24} ok={str(row.ok):<5} {row.code}"
                    + (f"  booking={row.booking_id}" if row.booking_id else "")
                )
    await dispose_engine()

    print("\n  Paste this table into the README's measured section for Phase 6.\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--business", default="clinic", help="slug: clinic or salon")
    parser.add_argument(
        "--budget",
        type=float,
        default=0.05,
        help="stop once this many dollars have been spent (default 0.05)",
    )
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    raise SystemExit(asyncio.run(main(parser.parse_args())))
