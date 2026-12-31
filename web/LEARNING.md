# Your component: `PushToTalkButton`

Everything else on the caller page is written. This one is yours, and I have
not implemented it. When you say you are done I will review it — what is right,
what to fix and why — and then you fix it.

```bash
cd web
npm install
npm test -- PushToTalkButton    # 11 failing tests, waiting for you
```

- **File to edit:** `src/components/PushToTalkButton.tsx`
- **Test (do not edit):** `src/components/PushToTalkButton.test.tsx`

---

## What it must do

A big circular button the caller **holds down** to speak, like a walkie-talkie.
Press and it starts listening; let go and it stops and sends what was heard.

It has to work three ways, because people use all three:

| Input | Press | Release |
|---|---|---|
| Mouse | `pointerdown` | `pointerup`, **and** `pointerleave` |
| Touch | `pointerdown` | `pointerup` |
| Keyboard | `keydown` on Space or Enter | `keyup` |

`pointerleave` is the one that is easy to miss. If the caller presses and then
slides their finger off the button, no `pointerup` ever fires on it — so
without that handler the page keeps recording for ever.

---

## The props

Already written in the file. Don't change them; the test depends on them.

```ts
interface PushToTalkButtonProps {
  onStart: () => void    // call when the hold begins
  onStop: () => void     // call when it ends
  listening: boolean     // the browser is actually listening right now
  busy?: boolean         // a turn is in flight; refuse to start another
  disabled?: boolean     // no recognition, or the mic is blocked
}
```

Two things worth noticing about this shape.

**The button does not own `listening`.** It is told. The browser decides when
recognition actually starts, and that is a moment or two after the press — so
if the button coloured itself "listening" on press it would be lying for those
few hundred milliseconds. This is **lifting state up**: the parent owns what is
shared, the child is told.

**`busy` and `disabled` are different.** `disabled` means it can never work
right now (no microphone). `busy` means not *yet* (we are waiting on a reply).
Both refuse a press; they read differently to the caller.

---

## The state

Exactly one piece:

```ts
const [held, setHeld] = useState(false)
```

That is all. You do **not** need `useEffect` or `useRef` here.

### The two React ideas this teaches

**`useState`** gives a component a value that survives re-renders, and a
setter. Calling the setter tells React the value changed, and React re-renders
the component so the screen matches. It returns a pair: `[value, setValue]`.

**Derived values, not duplicated state.** The label and the colours are worked
out *from* `held`, `listening`, `busy` and `disabled` on every render — you do
not store the label in state as well. Two copies of the same fact is how they
come to disagree: a `label` state would eventually say "Listening" under a
button that has already stopped.

---

## Hints for the tricky tests

**"does not fire again while already held"** — holding a key down makes the
browser repeat `keydown` over and over. Guard on `held` so only the first one
counts. This is why `held` is state rather than something you work out from the
props: it is the button's own fact, not the parent's.

**"releases when the pointer slides off"** — release in `pointerleave` too, but
only if it was held. Otherwise merely moving the mouse across the button calls
`onStop`.

**"will not start a new turn while one is still in flight"** — check `busy`
*before* calling `setHeld(true)`. If you set it first, the button is stuck
looking held with nothing listening.

**Keyboard** — `event.key` is `' '` for Space and `'Enter'` for Enter. Call
`event.preventDefault()` on Space, or the page scrolls underneath you.

---

## The label

The test checks text case-insensitively, so you have some freedom, but it must
contain:

| State | Must contain |
|---|---|
| idle | `hold to speak` |
| `listening` is true | `listening` |

Pick your own wording for `busy` and `disabled` — nothing tests those strings.

And `aria-pressed` must be `"false"` when not held and `"true"` when held. That
is how a screen reader announces a toggle; without it the button is silent
about the only thing it does.

---

## Styling

Tailwind v4 is set up — write utility classes directly in `className`. Nothing
is tested about appearance, so this is yours. Something like:

```
h-32 w-32 rounded-full text-sm font-semibold transition
```

and then colours that change with state. A suggestion, not a requirement:
slate when idle, emerald while listening, a ring while held so the press is
visible even before recognition has started.

Build the `className` from the state — a template string or an array you
`.join(' ')` is fine. Keep it one expression; a tangle of nested ternaries in
JSX is where this kind of component usually goes wrong.

---

## When you are done

Run the test. When all eleven pass, run the whole thing:

```bash
npm test
```

```bash
npm run typecheck
```

Then say so, and I will review it.

---

## Seeing it for real

```bash
uv run uvicorn app.main:app --reload
```

```bash
cd web && npm run dev
```

Open the URL Vite prints, in **Chrome, Edge or Safari** — Firefox needs 160+.
The dev server proxies the API to port 8000, so it is all one origin and the
microphone permission is asked for once.

Until your button works you can still drive the page by typing in the box at
the bottom, which goes through exactly the same code path as speaking.
