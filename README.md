# VoiceDesk

**Answers your customers and books appointments 24/7, by voice.**

A caller speaks in the browser — *"Do you have a slot tomorrow at five?"* — and
VoiceDesk understands, checks the diary, reads the details back, waits to be
told yes, and books. Staff watch the conversation and the bookings appear live.

Python/FastAPI with swappable speech and LLM providers, confirm-before-booking
enforced in code, and measured latency and cost per call.

---

## Status

Built in phases. **Phases 1 to 5 of 6 are complete.** The backend and the caller page are done; the staff page is next.

| Phase | What | State |
|---|---|---|
| 1 | Schema, migrations, clinic + salon seed data, slot engine | **done** |
| 2 | Tool functions, booking rules, relative date parsing | **done** |
| 3 | Provider layer (STT/LLM/TTS) with fakes, conversation loop | **done** |
| 4 | FastAPI endpoints, staff WebSocket, latency + cost logging | **done** |
| 5 | React caller page (push-to-talk, Web Speech, playback) | **done** |
| 6 | React staff page, Docker, screenshots, DEMO.md | |

Phases 1–3 need no API key and cost nothing to run.

---

## Quick start

Needs Python 3.12+, [uv](https://docs.astral.sh/uv/), and Docker.

```bash
git clone https://github.com/nisar-builds/voicedesk.git
cd voicedesk
```

```bash
cp .env.example .env
```

```bash
uv sync
```

```bash
docker compose up -d db
```

```bash
uv run alembic upgrade head
```

```bash
uv run python -m app.seed
```

```bash
uv run uvicorn app.main:app --reload
```

Then open <http://localhost:8000/docs>, or:

```bash
curl "localhost:8000/api/slots?service=Consultation&day=$(date -d tomorrow +%F)"
```

The default path needs only `ANTHROPIC_API_KEY` and `DATABASE_URL`, and
nothing at all until Phase 4 — Phases 1–3 make no model calls.

### Running without Docker

Any PostgreSQL 16 will do. The role needs permission to
`CREATE EXTENSION btree_gist` (the compose superuser has it); point
`DATABASE_URL` at it and run the migration.

---

## The API

| | |
|---|---|
| `POST /api/conversations` | Open a call. Tells the page how this deployment is wired. |
| `POST /text/turn` | **The real path.** The browser recognised the speech; this takes the words. |
| `POST /voice/turn` | Audio in, for the server-side STT swap. 400 on the default path, with the variable to change. |
| `POST /api/conversations/{id}/end` | Hang up. Anything awaiting confirmation is dropped. |
| `GET /api/staff/overview` | Today, tomorrow, callbacks, live calls, cost. Everything in one request. |
| `WS /ws/staff` | What has changed since. Send-only. |
| `GET /api/business`, `GET /api/slots`, `GET /health` | Read-only. |

`/text/turn` is the default because recognition happens in the browser, which
is why the default pipeline needs no audio infrastructure and no second key.

A turn answers with the reply, what it cost, where the time went, and what the
gateway decided:

```json
{
  "reply_text": "That's a consultation at five tomorrow. Shall I confirm?",
  "awaiting_confirmation": true,
  "tool_calls": [
    {"tool": "book_appointment", "decision": "previewed", "ok": true,
     "code": "awaiting_confirmation", "booking_id": null}
  ],
  "cost": {"input_tokens": 1200, "output_tokens": 40, "usd": 0.00028,
           "stt_ms": 0, "llm_ms": 740, "tts_ms": 0, "total_ms": 762},
  "degraded": null
}
```

`decision: "previewed"` with `booking_id: null` is the confirm-before-act
contract as the browser sees it: the caller has been read the details and
nothing has been written. A second connection to the database sees no new row
until `confirm` runs — there is a test that checks exactly that, over HTTP,
against real PostgreSQL.

### Retries, and failing honestly

Backoff on 429 and 5xx is the Anthropic SDK's own: it retries 408, 409, 429 and
5xx with exponential backoff and jitter, and obeys `retry-after` when the API
sends one. There is no second retry loop here — wrapping a client that already
retries multiplies the wait a caller sits through, and a hand-rolled loop would
ignore that header.

What this layer adds is the honest answer once retries are exhausted. A turn
whose model is unreachable still returns **200 with something to say**, because
a 500 would leave the caller listening to silence; the failure is reported in
`degraded`. A failure before the conversation starts — transcription down — is
a 503 with `Retry-After` when it may recover and a 502 when it will not, since
a browser that retries a permanent failure just prolongs the silence.

When the assistant cannot continue and the caller's number is known, a real
callback request is written and the reply says someone will ring back. When it
is not known, the reply gives the clinic's number instead — a promise nothing
would keep is worse than no promise.

### One turn at a time

Turns within a call are serialised. Two at once would interleave appends to the
conversation history, and an edited history is what the preserved-thinking
check rejects; worse, both could reach `confirm`. A caller cannot talk over
themselves, but a retried request or a double-tapped button can.

Per-process, like the staff feed — honest for one clinic on one worker, and
Redis pub/sub is the upgrade, behind the same interface.

### The first real call

Phases 1 to 4 were built and verified without an API key: the fakes cover the
whole conversation, including refusals, schema failures and a provider that is
down. Nothing in the test suite talks to the API, and no client is even
constructed until a real call.

When you do want real numbers:

```bash
uv run python scripts/first_real_call.py
```

It drives the same endpoints the React page will, against the real model, and
prints a per-stage latency and cost table — which is what the measured table
below is filled in from. It asks before spending anything, stops at a budget
you can set, and stops immediately on an error no further turn can get past.

---

## The caller page

React 19 + Vite + TypeScript + Tailwind in `web/`, TanStack Query for the
request state.

```bash
uv run uvicorn app.main:app --reload
```

```bash
cd web && npm install && npm run dev
```

Vite proxies `/api`, `/text`, `/voice` and `/ws` to port 8000, so the browser
sees one origin: no CORS preflight on every turn, and the microphone
permission is asked for once.

A turn: hold the button → the browser recognises speech and the level meter
moves → let go → the recognised text is posted to `/text/turn` → the reply is
appended to the transcript and spoken aloud.

**The transcript is not decoration.** Speech is gone the moment it is spoken,
so "shall I confirm?" is only a fair question if the caller can see what they
are confirming. A pending proposal says, in words, that nothing has been
booked yet.

**Typing works too.** It is the fallback where recognition is unavailable, and
it goes through exactly the same code path — which is also what the page tests
drive, since jsdom has no speech API.

### Where the audio actually goes

The careful version of the privacy claim. No audio reaches the VoiceDesk
server — only text does, which is a real property of this design. But MDN is
explicit that this is not the same as the audio staying on the machine:

> On some browsers, speech recognition uses a server-based recognition engine
> by default. Your audio is sent to a web service for recognition processing,
> so recognition won't work offline unless you require on-device recognition
> using `processLocally`.

So the page says both things. `PREFER_LOCAL` in `web/src/CallerPage.tsx` turns
on `processLocally`, and the notice under the button changes to match.

### Browser support

Recognition needs Chrome 139+, Edge, Safari 14.1+ (`webkitSpeechRecognition`,
still the only spelling there) or Firefox 160+. Both spellings are
feature-detected. Where it is missing the page says which browsers work and
leaves the typing box enabled, rather than showing a dead button.

`SpeechSynthesis`, used for the reply, is Baseline and needs none of this.

---

## Tests

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run ruff format --check .
```

Unit tests run on in-memory SQLite — no services to start. SQLite cannot
express the GiST exclusion constraint that stops a double booking, so the
tests which prove *the database itself* refuses one are marked `postgres` and
skipped by default. With compose up:

```bash
uv run pytest -m postgres
```

They build and drop a throwaway `voicedesk_test` database, so your
development data is untouched.

---

## How it works

```
browser mic -> browser speech-to-text -> text -> FastAPI
    -> Claude with tool calling -> booking tools -> PostgreSQL
    -> reply text -> browser text-to-speech -> spoken answer
                 \-> WebSocket -> staff page
```

Each stage is a provider behind an interface, chosen by environment variable:

| Stage | Default | Alternative | For tests |
|---|---|---|---|
| Speech to text | `browser` — Web Speech API, no key, no cost | `openai` | `fake` |
| Language model | `claude` — `claude-haiku-5-5` | `openai` | `fake` |
| Text to speech | `browser` — `SpeechSynthesis`, no key | `openai` | `fake` |

Each stage is chosen independently by an environment variable, and model
names come from the environment too, so trying a different model is a `.env`
edit rather than a commit. No client is constructed until the first real
call, which is why Phases 1 to 3 run and are tested without any key.

The `fake` providers are what make that true: a scripted model that returns
exactly the tool calls a test asks for, a speech-to-text that reads fixed
lines, and a text-to-speech that returns a real playable silent WAV. The
whole conversation — including a model that skips the read-back, invents a
tool, loops forever, or gets refused by a safety classifier — is tested
against them for nothing.

> **Our settings are read from `VOICEDESK_`-prefixed variables.** They were
> bare until `CLAUDE_EFFORT=high` turned up already set in the development
> environment and silently overrode `.env` — on a voice call that means every
> turn thinks for longer and costs more, with nothing to show why. The three
> conventional names (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `DATABASE_URL`)
> are accepted with or without the prefix.

Model names and prices come from the environment, never from a literal in the
call site. See `.env.example`.

### One enforcement layer

Every tool call goes through a single gateway that classifies it as a read or
a write, returns a **read-back preview** for writes instead of performing them,
and executes only once the caller has said yes. The rules — no booking in the
past, none outside opening hours, no double booking — live in Python, so a
model that skips the confirmation question still cannot book. Every attempt is
written to an audit log.

**The preview is the real operation, rolled back.** A proposed booking runs the
actual booking function, against the live diary, inside a savepoint that is
then undone. So there is no second copy of the rules to drift out of step, and
a read-back that says "five o'clock tomorrow with Dr Ayesha" is a time the
database has already agreed to. Confirming re-runs it for real, which re-checks
everything — a slot taken while the caller was being read the details is caught
there rather than written over.

Writing is therefore two round trips, structurally. `confirm` performs exactly
what was last proposed and takes no arguments of its own, so a model cannot
book something the caller never heard; `confirm` with nothing pending is a
refusal, not a booking. A model that claims "Booked!" without confirming is
simply lying, and the diary proves it — there is a test that asserts precisely
that.

That property is worth testing rather than asserting. An early version of the
gateway reset a flag the preview depended on, so the "preview" quietly
committed for real — caught by the test that asks a *second* database
connection whether anything is visible, since an in-process check could be
satisfied by a session that simply has not flushed yet. That test is still
there.

Each refusal carries a machine-readable code — `slot_taken`, `in_the_past`,
`outside_opening_hours`, `service_unknown`, `ambiguous_booking` — and a message
short enough to speak. The message explains *why*: "We're closed 12:45 to 14:15
on Fridays for Jummah prayer", not "no slots".

Double booking is blocked twice over: a PostgreSQL exclusion constraint that
holds under any interleaving, and a row lock plus re-check inside the writing
transaction. `tests/test_booking_rules.py` races two real connections for one
slot and asserts exactly one booking comes out.

---

## The domain

A fake clinic and a fake salon, both in Karachi, both seeded with two weeks of
appointments around today.

**Shifa Family Clinic** — three doctors; Consultation (20 min), Follow-up
(15 min), Vaccination (10 min), Health check (40 min). Open Mon–Fri 09:00–19:00
and Sat 10:00–16:00, closed Sunday, with a **Jummah prayer break on Friday,
12:45–14:15**.

**Gloss & Co Salon** — three stylists; Haircut, Blow dry, Hair colour,
Manicure, Bridal trial (25–120 min). Open Tue–Sun, closed Monday, same Friday
break.

All times are Asia/Karachi. Every stored timestamp is UTC; opening hours and
breaks are local wall-clock values, and the two only meet in
`app/domain/timeutil.py`. Switch preset with `BUSINESS_SLUG=salon`.

---

## Notes on the browser speech APIs

Two things worth knowing before you judge the architecture, both checked
against MDN's `browser-compat-data` rather than from memory:

**Recognition is not Chrome-only any more.** The unprefixed
`SpeechRecognition` constructor landed in Chrome 139 and Firefox 160; Safari
14.1+ and older Chrome need `webkitSpeechRecognition`. So feature-detect both:

```js
const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
```

Push-to-talk works most widely; `continuous` mode is Safari 17+ and is *not*
supported on Chrome for Android. Best results are still in Chrome and Edge.
Speech *synthesis* has been Baseline since 2018 and works everywhere.

**On privacy, precisely.** On the default path your caller's audio never
reaches the VoiceDesk server — only the recognised text does. That is a real
property, not a marketing line, and it is why the default needs no audio
infrastructure. But MDN is explicit that the browser may send the audio to a
recognition web service of its own, and Chrome does. If you need recognition
to be genuinely on-device, set `processLocally = true` (Chrome 139+, desktop
only) and handle the `phrases-not-supported` / `language-not-supported`
errors. Switching `STT_PROVIDER=openai` sends audio to OpenAI instead.

All data in this repository is invented. Phone numbers follow Pakistan's
`03XX` mobile shape but are placeholders (`0300 000000N`) that cannot reach
anyone.

---

## Layout

```
app/
  config.py          settings + the token price table
  domain/            pure booking logic: slots, dates, timezone handling
  db/                models, migrations' metadata, repository reads
  tools/             the seven booking tools — where every rule is enforced
  providers/         STT, LLM and TTS behind three interfaces, plus the fakes
  conversation/      system prompt, tool schemas, the gateway, the turn loop
  seed.py            clinic + salon fixtures
  main.py            FastAPI app
alembic/             migrations
tests/               pytest; `-m postgres` for the constraint and loop tests
web/                 React caller + staff pages (Phase 5-6)
```

---

## License

MIT — see [LICENSE](LICENSE).
