import type { FeedStatus } from '../../api/staffTypes'

const WORDING: Record<FeedStatus, { text: string; tone: string }> = {
  connecting: { text: 'connecting…', tone: 'bg-slate-700 text-slate-300' },
  live: { text: 'live', tone: 'bg-emerald-500/20 text-emerald-300' },
  reconnecting: { text: 'reconnecting…', tone: 'bg-amber-500/20 text-amber-300' },
  offline: { text: 'offline', tone: 'bg-rose-500/20 text-rose-300' },
}

/**
 * Whether the feed is actually up.
 *
 * Worth its own badge: a dashboard that has quietly lost its socket looks
 * exactly like a quiet afternoon, and staff would have no way to tell.
 */
export function FeedStatusBadge({ status }: { status: FeedStatus }) {
  const { text, tone } = WORDING[status]
  return (
    <span
      data-testid="feed-status"
      role="status"
      className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs ${tone}`}
    >
      <span
        aria-hidden
        className={`h-1.5 w-1.5 rounded-full ${
          status === 'live' ? 'animate-pulse bg-emerald-400' : 'bg-current'
        }`}
      />
      {text}
    </span>
  )
}
