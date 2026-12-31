# Recording the demo

A 75-second screen recording. Caller page on the left, front desk on the
right, both visible the whole time — the point of the demo is that the right
side moves when nobody touches it.

---

## Before you press record

```bash
docker compose up --build -d
```

```bash
docker compose exec app python -m app.seed
```

Re-seeding gives you a clean diary and puts "tomorrow" back where the script
expects it.

Then:

- **Chrome or Edge**, two windows side by side. Not Firefox below 160, and not
  a browser where you have refused the microphone before — clear the
  permission first if so.
- Left: <http://localhost:8000/> — click **Hold to speak** once and allow the
  microphone, *before* recording, so the permission prompt is not in the take.
- Right: <http://localhost:8000/staff> — check the badge says **live**. If it
  says reconnecting, the app container is not up yet.
- Turn **Show latency & cost** on, on the caller page.
- Volume up. The reply is spoken aloud and that is half the demo.
- Mute notifications.

A quiet room matters more than a good microphone. Browser recognition is
unforgiving of background noise, and a misrecognised sentence is a wasted
take.

---

## The script

Hold the button while speaking each line. Release and wait for the spoken
reply before the next one.

### 1. The clinic (0:00 – 0:10)

Start on the **front desk**. Say, or caption:

> "This is tomorrow at a fake clinic. Fifteen appointments, three
> practitioners. Nobody has called yet."

Scroll the **Tomorrow** column once, slowly, so the diary is visibly real.
Then move to the caller page.

### 2. Booking a slot (0:10 – 0:35)

The longest section. Let it breathe.

> **"Do you have a consultation tomorrow evening?"**

It offers two times. Then:

> **"Five o'clock please. My name is Ali Raza, zero three zero zero, zero zero
> zero zero zero zero one."**

It reads the details back and asks you to confirm. **Let this land** — this is
the part that matters, and it is worth a second of silence. Then:

> **"Yes please."**

Point at the front desk as it answers: the booking appears in **Tomorrow**,
highlighted, and the transcript on the left of that page fills in. Nobody
reloaded anything.

### 3. Moving it (0:35 – 0:50)

> **"Actually, could you move that to six?"**

It reads the change back. Confirm:

> **"Yes."**

On the front desk the booking **moves in place** — same reference number, new
time. Worth saying out loud: it is rescheduled, not cancelled-and-rebooked, so
the caller's number stays valid.

### 4. Urdu (0:50 – 1:05)

Switch the language selector to **اردو**, then:

> **"آپ کتنے بجے بند کرتے ہیں؟"**
> *(What time do you close?)*

It answers in Urdu, in an Urdu voice. The language picker matters here — it
sets the recognition language *and* the voice, so an Urdu reply is not read
aloud by an English voice.

### 5. What it cost (1:05 – 1:15)

Back to the front desk. Finish on the four tiles at the top:

> "Four turns. Under a cent. Under a second a turn, and none of the audio ever
> reached the server."

Hold there for two seconds, then stop.

---

## If a take goes wrong

**It misheard you.** Don't fight it — stop, re-seed, start again. A take where
you repeat yourself is worse than a retake.

**It offers the wrong times.** The clinic closes at 19:00, so "evening" is
roughly 17:00–18:45. Asking for eight o'clock gets a polite refusal, which is
a fine thing to show deliberately but not by accident.

**Nothing on the front desk moves.** Check the badge. Reconnecting means the
app restarted; reload that page and the overview is re-fetched.

**"Nothing has been booked yet" stays up.** It is waiting for a yes. Say
"yes please" clearly — and if it still will not take it, that is the
confirm-before-act gate doing its job, which is worth keeping in the take.

---

## Showing the refusal, if you want 15 seconds more

Between sections 3 and 4:

> **"Can I come at midnight?"**

It declines and offers the nearest real opening instead. Useful, because it
shows the rule lives in Python and not in the prompt — the model cannot talk
its way past it. Confirm that by killing the model entirely:

```bash
docker compose exec app env VOICEDESK_LLM_PROVIDER=fake python -c "print('still cannot book outside hours')"
```

— or more honestly, point at `tests/test_booking.py`, where the same refusal
is asserted with no model in the loop at all.
