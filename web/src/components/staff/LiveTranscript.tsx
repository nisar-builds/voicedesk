import type { ConversationSummary } from '../../api/staffTypes'

function started(iso: string): string {
  const d = new Date(iso)
  return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
}

export function LiveTranscript({ conversation }: { conversation: ConversationSummary }) {
  const active = conversation.status === 'active'

  return (
    <article
      data-testid={`conversation-${conversation.id}`}
      className={[
        'rounded-lg border p-3',
        active ? 'border-sky-500/40 bg-sky-500/5' : 'border-slate-800 bg-slate-900/60',
      ].join(' ')}
    >
      <header className="flex items-baseline justify-between gap-2">
        <span className="flex items-baseline gap-2 truncate">
          {active && (
            <span
              aria-hidden
              className="inline-block h-2 w-2 shrink-0 animate-pulse rounded-full bg-sky-400"
            />
          )}
          <span className="truncate text-sm text-slate-100">
            {conversation.customer_name || 'Caller'}
          </span>
          {conversation.phone && (
            <span className="shrink-0 font-mono text-xs text-slate-500">{conversation.phone}</span>
          )}
        </span>
        <span className="shrink-0 text-xs text-slate-500">
          {active ? 'on the line' : `ended · ${started(conversation.started_at)}`}
        </span>
      </header>

      {conversation.awaiting_confirmation && (
        <p className="mt-2 rounded border border-amber-400/40 bg-amber-400/10 px-2 py-1 text-xs text-amber-200">
          Waiting for the caller to confirm — nothing is booked yet.
        </p>
      )}

      <ol className="mt-2 space-y-1">
        {conversation.turns.length === 0 && (
          <li className="text-xs text-slate-600">No turns yet.</li>
        )}
        {conversation.turns.map((turn) => (
          <li
            key={turn.index}
            className={[
              'text-xs leading-snug',
              turn.role === 'caller' ? 'text-slate-300' : 'text-slate-400',
            ].join(' ')}
          >
            <span className="mr-1 font-semibold uppercase tracking-wide text-slate-600">
              {turn.role === 'caller' ? 'caller' : 'desk'}
            </span>
            {turn.text}
          </li>
        ))}
      </ol>

      {conversation.cost_usd > 0 && (
        <footer className="mt-2 font-mono text-xs text-slate-600">
          {(conversation.cost_usd * 100).toFixed(3)}¢ this call
        </footer>
      )}
    </article>
  )
}
