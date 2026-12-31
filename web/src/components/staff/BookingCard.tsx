import type { Booking } from '../../api/staffTypes'
import { isInProgress } from './bookingTime'

export function BookingCard({
  booking,
  now,
  highlighted = false,
}: {
  booking: Booking
  now: Date
  /** Just changed on the live feed — worth the eye being drawn to it. */
  highlighted?: boolean
}) {
  const live = isInProgress(booking, now)

  return (
    <li
      data-testid={`booking-${booking.id}`}
      className={[
        'flex items-baseline gap-3 rounded-lg border px-3 py-2 transition-colors',
        highlighted
          ? 'border-amber-400/60 bg-amber-400/10'
          : live
            ? 'border-emerald-500/50 bg-emerald-500/10'
            : 'border-slate-800 bg-slate-900/60',
      ].join(' ')}
    >
      <span className="w-20 shrink-0 font-mono text-sm text-slate-300">{booking.when}</span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm text-slate-100">{booking.customer_name}</span>
        <span className="block truncate text-xs text-slate-400">
          {booking.service} · {booking.practitioner}
        </span>
      </span>
      <span className="shrink-0 text-right">
        <span className="block font-mono text-xs text-slate-500">{booking.phone}</span>
        {live && <span className="text-xs text-emerald-400">in progress</span>}
        {highlighted && !live && <span className="text-xs text-amber-300">just changed</span>}
      </span>
    </li>
  )
}
