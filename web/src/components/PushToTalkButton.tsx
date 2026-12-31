/**
 * ============================================================================
 *  YOURS TO WRITE. I have deliberately not implemented this.
 * ============================================================================
 *
 * Read `web/LEARNING.md` first — it explains what this must do, the props,
 * the state, and the React ideas it teaches. The short version is below.
 *
 * WHAT IT MUST DO
 *   A big circular button the caller holds down to speak. On press it calls
 *   `onStart`; on release it calls `onStop`. While held it looks and reads as
 *   "listening". It must work with a mouse, a finger, and the keyboard.
 *
 * PROPS (the interface is already written for you — do not change it, the
 * test depends on it)
 *
 * STATE
 *   One piece: whether the button is currently held. `useState<boolean>`.
 *   You do NOT need `useEffect` or `useRef` for the basic version.
 *
 * THE REACT IDEAS THIS TEACHES
 *   - props: values passed in from the parent, read-only inside.
 *   - useState: a value that, when changed, makes React re-render.
 *   - event handlers: functions React calls on pointer and keyboard events.
 *   - derived className: computing what it looks like from state, rather than
 *     storing the appearance as state as well.
 *
 * RUN THE TEST
 *   cd web && npm test -- PushToTalkButton
 *
 * All eleven tests fail right now. That is expected: make them pass one at a
 * time, top to bottom. They are written to describe the behaviour, so read a
 * failing test before guessing at a fix.
 *
 * When you are done, say so and I will review it.
 */

export interface PushToTalkButtonProps {
  /** Call this when the caller starts holding the button. */
  onStart: () => void
  /** Call this when they let go. */
  onStop: () => void
  /** True while the browser is actually listening. */
  listening: boolean
  /** True while a turn is in flight — the button must not start another. */
  busy?: boolean
  /** True when speech recognition is unavailable or the mic is blocked. */
  disabled?: boolean
}

export function PushToTalkButton(_props: PushToTalkButtonProps) {
  // TODO: this is yours. Delete this whole body and write it.
  //
  // Sketch of the shape, to get you started:
  //
  //   const [held, setHeld] = useState(false)
  //
  //   function press() { ... }     // guard on disabled/busy, setHeld, onStart
  //   function release() { ... }   // only if held: setHeld(false), onStop
  //
  //   return (
  //     <button
  //       type="button"
  //       onPointerDown={...}
  //       onPointerUp={...}
  //       onPointerLeave={...}     // dragging off the button must release it
  //       onKeyDown={...}          // Space and Enter
  //       onKeyUp={...}
  //       disabled={...}
  //       aria-pressed={...}
  //       className={...}
  //     >
  //       {label}
  //     </button>
  //   )
  //
  // The test tells you the exact label text and aria attributes it expects.
  //
  // Until then the page shows the placeholder below so it still makes sense
  // to look at. It is deliberately NOT a <button>, so every test keeps
  // failing until the real thing is here — delete it along with this comment.
  return (
    <div
      aria-hidden
      className="flex h-32 w-32 items-center justify-center rounded-full border-2 border-dashed border-slate-700 p-4 text-center text-xs leading-tight text-slate-600"
    >
      PushToTalkButton
      <br />
      goes here
    </div>
  )
}
