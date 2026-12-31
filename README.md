# VoiceDesk

**Answers your customers and books appointments 24/7, by voice.**

A caller speaks in the browser — *"Do you have a slot tomorrow at five?"* — and
VoiceDesk understands, checks the diary, reads the details back, waits to be
told yes, and books. Staff watch the conversation and the bookings appear live.

Python/FastAPI with swappable speech and LLM providers, confirm-before-booking
enforced in code, and measured latency and cost per call.

---

## Status

Built in phases. **Phases 1 and 2 of 6 are complete.**

| Phase | What | State |
|---|---|---|
| 1 | Schema, migrations, clinic + salon seed data, slot engine | **done** |
| 2 | Tool functions, booking rules, relative date parsing | **done** |
| 3 | Provider layer (STT/LLM/TTS) with fakes, conversation loop | |
| 4 | FastAPI endpoints, staff WebSocket, latency + cost logging | |
| 5 | React caller page (push-to-talk, Web Speech, playback) | |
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

| Stage | Default | Alternative |
|---|---|---|
| Speech to text | `browser` — Web Speech API, no key, no cost | `openai` |
| Language model | `claude` — `claude-haiku-5-5` | `openai` |
| Text to speech | `browser` — `SpeechSynthesis`, no key | `openai` |

Model names and prices come from the environment, never from a literal in the
call site. See `.env.example`.

### One enforcement layer

Every tool call goes through a single gateway that classifies it as a read or
a write, returns a **read-back preview** for writes instead of performing them,
and executes only once the caller has said yes. The rules — no booking in the
past, none outside opening hours, no double booking — live in Python, so a
model that skips the confirmation question still cannot book. Every attempt is
written to an audit log. (The rules are in place as of Phase 2; the gateway
that wraps them with confirm-before-act lands in Phase 3.)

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
  domain/            pure booking logic: slots, timezone handling
  db/                models, migrations' metadata, repository reads
  seed.py            clinic + salon fixtures
  main.py            FastAPI app
alembic/             migrations
tests/               pytest; `-m postgres` for the constraint tests
web/                 React caller + staff pages (Phase 5-6)
```

---

## License

MIT — see [LICENSE](LICENSE).
