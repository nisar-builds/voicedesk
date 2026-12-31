import type { Booking } from '../../api/staffTypes'

/** True while `now` falls inside the booking. */
export function isInProgress(booking: Booking, now: Date): boolean {
  const start = new Date(booking.starts_at).getTime()
  const end = new Date(booking.ends_at).getTime()
  const t = now.getTime()
  return t >= start && t < end
}
