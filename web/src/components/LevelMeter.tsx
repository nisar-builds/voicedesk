/**
 * Shows that the microphone is hearing something.
 *
 * Presentational: it is given a number and draws it. Keeping the Web Audio
 * work in `useMicLevel` and the drawing here means this can be looked at in a
 * test without an AudioContext anywhere near it.
 */

export interface LevelMeterProps {
  /** 0 to 1. */
  level: number
  active: boolean
}

const BARS = 16

export function LevelMeter({ level, active }: LevelMeterProps) {
  // Which bars are lit. Derived from the prop on every render rather than
  // stored — two copies of the same fact is how they come to disagree.
  const lit = active ? Math.round(level * BARS) : 0

  return (
    <div
      className="flex h-8 items-end justify-center gap-[3px]"
      role="meter"
      aria-label="Microphone level"
      aria-valuenow={Math.round(level * 100)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      {Array.from({ length: BARS }, (_, index) => {
        const on = index < lit
        // Taller towards the middle, so it reads as a level and not a loader.
        const height = 30 + Math.sin((index / (BARS - 1)) * Math.PI) * 70
        return (
          <span
            key={index}
            data-testid="level-bar"
            data-on={on || undefined}
            className={`w-[3px] rounded-full transition-[background-color,opacity] duration-75 ${
              on ? 'bg-emerald-400' : 'bg-slate-700'
            }`}
            style={{ height: `${height}%`, opacity: on ? 1 : 0.5 }}
          />
        )
      })}
    </div>
  )
}
