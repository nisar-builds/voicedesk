import type { Callback } from '../../api/staffTypes'

export function CallbackCard({ callback }: { callback: Callback }) {
  return (
    <li
      data-testid={`callback-${callback.id}`}
      className="rounded-lg border border-rose-500/30 bg-rose-500/5 px-3 py-2"
    >
      <div className="flex items-baseline justify-between gap-3">
        <span className="truncate text-sm text-slate-100">{callback.customer_name}</span>
        <span className="shrink-0 font-mono text-xs text-slate-400">{callback.phone}</span>
      </div>
      <p className="mt-1 text-xs leading-snug text-slate-400">{callback.reason}</p>
    </li>
  )
}
