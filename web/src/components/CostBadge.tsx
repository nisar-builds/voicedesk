/**
 * What one turn cost, and where the time went.
 *
 * On the caller page this is normally hidden — a customer does not care — but
 * it is the thing a clinic owner asks about first, so it is one toggle away
 * rather than buried in a log.
 *
 * Costs here are fractions of a cent, so they are shown in cents to three
 * decimals: "$0.000280" reads as zero at a glance, which is the wrong
 * impression in both directions.
 */

import type { TurnCost } from '../api/types'

export interface CostBadgeProps {
  cost: TurnCost
}

function cents(usd: number): string {
  return `${(usd * 100).toFixed(3)}¢`
}

export function CostBadge({ cost }: CostBadgeProps) {
  const stages: Array<[string, number]> = [
    ['speech', cost.stt_ms],
    ['model', cost.llm_ms],
    ['voice', cost.tts_ms],
  ]
  const measured = stages.filter(([, ms]) => ms > 0)

  return (
    <dl
      data-testid="cost-badge"
      className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 font-mono text-[10px] text-slate-500"
    >
      <div className="flex gap-1">
        <dt className="sr-only">Total time</dt>
        <dd className="text-slate-400">{cost.total_ms} ms</dd>
      </div>

      {measured.map(([name, ms]) => (
        <div key={name} className="flex gap-1">
          <dt>{name}</dt>
          <dd>{ms} ms</dd>
        </div>
      ))}

      <div className="flex gap-1">
        <dt className="sr-only">Cost</dt>
        <dd className="text-slate-400">{cents(cost.usd)}</dd>
      </div>

      <div className="flex gap-1" title="input / output tokens">
        <dt className="sr-only">Tokens</dt>
        <dd>
          {cost.input_tokens}↓ {cost.output_tokens}↑
        </dd>
      </div>

      {cost.cache_read_tokens > 0 && (
        <div className="flex gap-1" title="input tokens served from the prompt cache">
          <dt>cached</dt>
          <dd className="text-emerald-500/70">{cost.cache_read_tokens}</dd>
        </div>
      )}
    </dl>
  )
}
