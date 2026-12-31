/**
 * Hold to speak.
 *
 * A walkie-talkie button: press and it starts listening, let go and it stops
 * and sends what was heard. It has to work with a mouse, a finger and the
 * keyboard, because people use all three.
 *
 * Two decisions worth knowing about:
 *
 * **It does not own `listening`.** It is told. The browser decides when
 * recognition actually begins, and that is a moment after the press — so a
 * button that coloured itself "listening" on press would be lying for those
 * few hundred milliseconds. `held` (mine) and `listening` (theirs) are
 * genuinely different facts, which is why both are here.
 *
 * **No pointer capture.** Capturing the pointer would stop `pointerleave`
 * firing, and that event is the one that saves a caller who presses and then
 * slides their finger off: without it, nothing ever releases and the page
 * records for ever.
 */

import { useState } from 'react'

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

const HOLD_KEYS = new Set([' ', 'Enter'])

export function PushToTalkButton({
  onStart,
  onStop,
  listening,
  busy = false,
  disabled = false,
}: PushToTalkButtonProps) {
  const [held, setHeld] = useState(false)

  // `disabled` is "never, right now"; `busy` is "not yet". Both refuse a
  // press, and they read differently to the caller.
  const refusing = disabled || busy

  function press() {
    // Guarding on `held` is what makes a held key harmless: a key held down
    // repeats keydown over and over, and only the first one is a press.
    if (refusing || held) return
    setHeld(true)
    onStart()
  }

  function release() {
    // Only if it was actually held — otherwise moving the mouse across the
    // button would call onStop.
    if (!held) return
    setHeld(false)
    onStop()
  }

  // Worked out from state on every render rather than stored alongside it.
  // Two copies of the same fact is how they come to disagree.
  const label = disabled
    ? 'Unavailable'
    : busy
      ? 'One moment…'
      : listening || held
        ? 'Listening…'
        : 'Hold to speak'

  const tone = disabled
    ? 'border-slate-800 bg-slate-900 text-slate-600'
    : busy
      ? 'border-slate-700 bg-slate-900 text-slate-500'
      : listening
        ? 'border-emerald-400 bg-emerald-500/15 text-emerald-200'
        : held
          ? 'border-sky-400 bg-sky-500/15 text-sky-200'
          : 'border-slate-600 bg-slate-800 text-slate-200 hover:border-slate-400'

  return (
    <button
      type="button"
      disabled={disabled}
      aria-pressed={held}
      aria-label={listening ? 'Listening. Release to send.' : 'Hold to speak'}
      onPointerDown={press}
      onPointerUp={release}
      onPointerLeave={release}
      onPointerCancel={release}
      onKeyDown={(event) => {
        if (!HOLD_KEYS.has(event.key)) return
        // Space scrolls the page otherwise, and Enter would also fire click.
        event.preventDefault()
        press()
      }}
      onKeyUp={(event) => {
        if (!HOLD_KEYS.has(event.key)) return
        event.preventDefault()
        release()
      }}
      className={[
        'flex h-32 w-32 select-none items-center justify-center rounded-full border-2',
        'text-sm font-semibold transition-all duration-150',
        'focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-sky-500/40',
        'disabled:cursor-not-allowed',
        held ? 'scale-95' : 'scale-100',
        listening ? 'animate-pulse' : '',
        tone,
      ].join(' ')}
    >
      {label}
    </button>
  )
}
