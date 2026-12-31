/**
 * The conversation as text, both sides.
 *
 * A voice interface still needs this. Speech is gone the moment it is spoken,
 * so without a transcript the caller cannot check what the assistant heard, or
 * what it said it was about to book — and "shall I confirm?" is only a fair
 * question if they can see what they are confirming.
 */

import type { TranscriptLine } from '../api/types'
import { CostBadge } from './CostBadge'

export interface TranscriptProps {
  lines: TranscriptLine[]
  /** Show per-turn latency and cost. Off by a toggle on the page. */
  showCost: boolean
}

export function Transcript({ lines, showCost }: TranscriptProps) {
  if (lines.length === 0) {
    return (
      <p className="py-12 text-center text-sm text-slate-500">
        Hold the button and ask about an appointment.
      </p>
    )
  }

  return (
    // aria-live lets a screen reader announce replies as they arrive. The
    // caller may be looking at the button, not the text.
    <ol className="flex flex-col gap-3" aria-live="polite" aria-relevant="additions">
      {lines.map((line) => (
        <li
          key={line.id}
          data-testid={`line-${line.role}`}
          className={line.role === 'caller' ? 'self-end' : 'self-start'}
          style={{ maxWidth: '85%' }}
        >
          <div
            className={[
              'rounded-2xl px-4 py-2.5 text-sm leading-relaxed',
              line.role === 'caller'
                ? 'bg-sky-500/15 text-sky-100'
                : 'bg-slate-800 text-slate-100',
              line.interim ? 'opacity-50 italic' : '',
            ].join(' ')}
          >
            {line.text}
          </div>

          {line.awaitingConfirmation && (
            <p className="mt-1 px-1 text-xs font-medium text-amber-300">
              Waiting for you to confirm — nothing has been booked yet.
            </p>
          )}

          {line.degraded && (
            <p className="mt-1 px-1 text-xs text-rose-300">
              Something went wrong on our side.
            </p>
          )}

          {line.toolCalls && line.toolCalls.length > 0 && (
            <ul className="mt-1 flex flex-wrap gap-1 px-1">
              {line.toolCalls.map((call, index) => (
                <li
                  key={`${call.tool}-${index}`}
                  className="rounded bg-slate-800/60 px-1.5 py-0.5 font-mono text-[10px] text-slate-400"
                  title={call.code}
                >
                  {call.tool}:{call.decision}
                </li>
              ))}
            </ul>
          )}

          {showCost && line.cost && <CostBadge cost={line.cost} />}
        </li>
      ))}
    </ol>
  )
}
