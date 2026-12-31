# The React in this project, explained

You know FastAPI; this is the other half. Rather than a tour of React, this
walks through the pieces actually in `web/src` and the idea each one is there
to teach — in the order they are worth reading.

---

## 1. `components/PushToTalkButton.tsx` — state and props

The smallest component with real behaviour. Start here.

```ts
interface PushToTalkButtonProps {
  onStart: () => void
  onStop: () => void
  listening: boolean
  busy?: boolean
  disabled?: boolean
}
```

**Props** are the arguments a component is called with. They come from the
parent and the component never writes to them.

**State** is a value the component owns that survives re-renders. `useState`
returns a pair — the value and a setter — and calling the setter tells React to
render again so the screen matches:

```ts
const [held, setHeld] = useState(false)
```

That is the only state in the button. Three things follow from it.

**The button does not own `listening`.** It is told. The browser decides when
recognition really starts, a moment after the press, so a button that coloured
itself "listening" on press would be lying for those few hundred milliseconds.
`held` is the button's own fact; `listening` is the browser's. Keeping them
separate is what React calls *lifting state up*: whatever is shared lives in
the parent.

**The label is derived, never stored.** It is worked out from `held`,
`listening`, `busy` and `disabled` on every render. A second piece of state
holding the label would eventually disagree with the first — that is how a
button comes to say "Listening" under a microphone that has stopped.

**One guard does the hard work.** A key held down repeats `keydown` over and
over, so `press()` returns early if `held` is already true. Without it one hold
fires `onStart` twenty times.

Also worth noticing: `pointerleave` releases as well as `pointerup`. If the
caller presses and slides their finger off the button, no `pointerup` ever
arrives — and the page would record for ever. That one line is the difference
between a button that works and one that works *in testing*.

---

## 2. `hooks/useSpeechRecognition.ts` — custom hooks, `useRef`, `useEffect`

A **custom hook** is a function starting with `use` that calls other hooks. It
is how you reuse stateful logic without a wrapper component. This one wraps the
browser's speech API and hands back `{ supported, listening, start, stop,
error }`.

**`useEffect`** runs after render and is for synchronising with things outside
React — a socket, a timer, an event listener. It returns a cleanup function
that React calls before the next run and on unmount. Here it builds the
recogniser once and tears it down on unmount.

**`useRef`** holds a mutable value that does *not* trigger a re-render. Two
uses here, and they are different:

```ts
const onResultRef = useRef(onResult)
useEffect(() => { onResultRef.current = onResult }, [onResult])
```

The recogniser's event handlers are built once. If they captured `onResult`
directly they would capture the *first* one for ever and post the first turn's
text repeatedly — a **stale closure**, the single most common React bug. The
ref is a box the handlers read through, so they always see the newest callback
without the recogniser being rebuilt on every render.

Note the assignment happens *in an effect*, not during render. Mutating a ref
while rendering is unsafe under concurrent rendering, and the linter will say
so.

---

## 3. `hooks/useMicLevel.ts` — cleaning up after yourself

Web Audio, an `AnalyserNode`, and a `requestAnimationFrame` loop. The reason it
exists: the Web Speech API tells you nothing about volume, and a caller holding
a button with no sign that anything is being heard cannot tell "listening" from
"broken".

The lesson is the cleanup. It cancels the animation frame, closes the
`AudioContext` and stops every microphone track. Forget any one of those and
the recording indicator stays lit in the user's tab after they navigate away —
which looks, reasonably, like spyware.

---

## 4. `CallerPage.tsx` — TanStack Query

Server state is not component state. It can be stale, it can fail, it can be
loading, and two components asking for the same thing should not fetch twice.
TanStack Query owns all of that.

```ts
const call = useQuery({ queryKey: ['conversation'], queryFn: startConversation })
const turn = useMutation({ mutationFn: sendTurn })
```

**`useQuery`** is for reading: it caches by `queryKey`, and gives you
`data`, `isPending` and `isError` rather than three `useState`s you maintain by
hand. **`useMutation`** is for writing — it does not cache, and you fire it
with `.mutate()`.

The rule of thumb: `useState` for what the user is doing right now (the text
in the box, whether the cost panel is open), TanStack Query for anything that
came from the server.

---

## 5. `hooks/useStaffFeed.ts` — a subscription, and one architectural rule

The WebSocket hook. Same stale-closure trick as the speech hook, plus a
reconnect with exponential backoff, plus the rule that matters most:

> **The socket says *that* something changed. The page then re-fetches.**

It never applies an event as a patch to its own copy of the data. A page that
patches drifts out of sync the first time an event is dropped — and stays
wrong, silently, until somebody reloads. Re-fetching costs a few hundred
milliseconds of staleness and cannot drift.

That is why `onEvent` calls `queryClient.invalidateQueries(...)` and nothing
else. Query refetches; the page re-renders; the dashboard is right again.

---

## 6. `StaffPage.tsx` — derived values and one JavaScript trap

```ts
const activeCalls = useMemo(
  () => (data?.conversations ?? []).filter((c) => c.status === 'active').length,
  [data],
)
```

**`useMemo`** caches a computed value until its dependencies change. Reach for
it when the computation is genuinely expensive or the result is a new object
each render — not reflexively, since it is not free.

And the trap, which bit this page for real:

```ts
// Wrong: 0 is falsy, so a real measurement of 0 ms renders as "—"
value={data?.average_total_ms ? `${data.average_total_ms} ms` : '—'}

// Right: only null and undefined mean "no data"
value={data?.average_total_ms == null ? '—' : `${data.average_total_ms} ms`}
```

Same mistake as the backend's `stt_ms` bug: treating `0` as absent. In any
measurement, zero is a value.

---

## Running it

```bash
cd web && npm install && npm run dev
```

```bash
npm test
```

```bash
npm run typecheck && npm run lint
```

The tests are worth reading alongside the components. `PushToTalkButton.test.tsx`
in particular documents the behaviour in eleven small assertions — including
the keyboard one, where `[Space]` sends the physical key the browser sends and
`{Space}` would send the literal string `"Space"`, which nothing does.
