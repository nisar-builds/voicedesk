/** What the staff page receives. Mirrors app/api/schemas.py. */

export interface Booking {
  id: number
  starts_at: string
  ends_at: string
  /** Already formatted in the clinic's timezone by the server — "5:00 pm". */
  when: string
  day: string
  service: string
  practitioner: string
  customer_name: string
  phone: string
  status: string
  notes: string
}

export interface Callback {
  id: number
  customer_name: string
  phone: string
  reason: string
  status: string
  created_at: string
}

export interface StaffTurn {
  index: number
  role: string
  text: string
  total_ms: number | null
  cost_usd: number
}

export interface ConversationSummary {
  id: number
  status: string
  customer_name: string
  phone: string | null
  language: string | null
  started_at: string
  turns: StaffTurn[]
  awaiting_confirmation: boolean
  cost_usd: number
}

export interface StaffOverview {
  business: string
  today: string
  now: string
  today_bookings: Booking[]
  tomorrow_bookings: Booking[]
  callbacks: Callback[]
  conversations: ConversationSummary[]
  cost_usd_today: number
  turns_today: number
  average_total_ms: number | null
}

/**
 * An event off the socket.
 *
 * `event` is the discriminator; `data` is deliberately loose. The socket is a
 * notification that something changed, not the change itself — the page
 * re-fetches the overview rather than trying to apply a diff it was sent.
 * Getting that backwards is how live dashboards drift out of sync with the
 * database and stay wrong until someone reloads.
 */
export interface FeedEvent {
  event:
    | 'connected'
    | 'ping'
    | 'turn'
    | 'booking.changed'
    | 'callback.created'
    | 'conversation.started'
    | 'conversation.ended'
  at: string
  data: Record<string, unknown>
}

export type FeedStatus = 'connecting' | 'live' | 'reconnecting' | 'offline'
