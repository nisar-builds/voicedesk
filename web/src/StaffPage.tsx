/**
 * What the front desk sees while the assistant is on a call.
 *
 * Read-only on purpose. Staff book and cancel in the clinic's own system;
 * this is a window onto a call in progress, not a second place to change
 * things. Two systems that can both write to a diary disagree eventually.
 *
 * The live update rule: the socket says *that* something changed and the page
 * re-fetches the overview. It never applies an event as a patch. Dropping one
 * event then costs a few hundred milliseconds of staleness rather than
 * leaving the page permanently wrong in a way nobody notices.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'

import { getStaffOverview } from './api/client'
import type { Booking, FeedEvent } from './api/staffTypes'
import { BookingCard } from './components/staff/BookingCard'
import { CallbackCard } from './components/staff/CallbackCard'
import { FeedStatusBadge } from './components/staff/FeedStatusBadge'
import { LiveTranscript } from './components/staff/LiveTranscript'
import { StatTile } from './components/staff/StatTile'
import { useStaffFeed } from './hooks/useStaffFeed'

/** How long a changed booking stays highlighted. */
const HIGHLIGHT_MS = 8000

/** Keeps "in progress" honest without re-fetching. */
function useClock(everyMs = 30_000): Date {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), everyMs)
    return () => clearInterval(timer)
  }, [everyMs])
  return now
}

function money(usd: number): string {
  return usd >= 1 ? `$${usd.toFixed(2)}` : `${(usd * 100).toFixed(2)}¢`
}

export function StaffPage() {
  const queryClient = useQueryClient()
  const now = useClock()
  const [changed, setChanged] = useState<Set<number>>(() => new Set())

  const overview = useQuery({
    queryKey: ['staff-overview'],
    queryFn: () => getStaffOverview(),
    // A slow fallback in case the socket is down; the feed does the real work.
    refetchInterval: 60_000,
  })

  const onEvent = useCallback(
    (event: FeedEvent) => {
      // Everything that is not a ping means the overview is now stale.
      void queryClient.invalidateQueries({ queryKey: ['staff-overview'] })

      if (event.event === 'booking.changed') {
        const id = event.data.booking_id
        if (typeof id === 'number') {
          setChanged((previous) => new Set(previous).add(id))
          setTimeout(() => {
            setChanged((previous) => {
              const next = new Set(previous)
              next.delete(id)
              return next
            })
          }, HIGHLIGHT_MS)
        }
      }
    },
    [queryClient],
  )

  const feed = useStaffFeed(onEvent)
  const data = overview.data

  const activeCalls = useMemo(
    () => (data?.conversations ?? []).filter((c) => c.status === 'active').length,
    [data],
  )

  if (overview.isError) {
    return (
      <main className="mx-auto max-w-5xl px-4 py-10">
        <h1 className="text-xl font-semibold text-slate-100">VoiceDesk — front desk</h1>
        <p role="alert" className="mt-3 text-sm text-rose-300">
          {(overview.error as Error).message}
        </p>
        <button
          type="button"
          onClick={() => void overview.refetch()}
          className="mt-3 rounded border border-slate-600 px-3 py-1.5 text-sm text-slate-200 hover:border-slate-400"
        >
          Try again
        </button>
      </main>
    )
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col gap-5 px-4 py-6">
      <header className="flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">VoiceDesk — front desk</h1>
          <p className="text-sm text-slate-400">
            {data ? data.business : 'Loading…'}
            {data && <span className="text-slate-600"> · {data.today}</span>}
          </p>
        </div>
        <FeedStatusBadge status={feed.status} />
      </header>

      <section aria-label="Today at a glance" className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <StatTile label="On the line" value={String(activeCalls)} />
        <StatTile label="Booked today" value={String(data?.today_bookings.length ?? 0)} />
        <StatTile
          label="Spent today"
          value={data ? money(data.cost_usd_today) : '—'}
          hint={data ? `${data.turns_today} turns` : undefined}
        />
        <StatTile
          label="Avg. turn"
          // `?? null`, not a truthiness check: an average of 0 ms is a real
          // measurement (the fake providers are instant), and treating it as
          // "no data" hides a working pipeline behind a dash.
          value={data?.average_total_ms == null ? '—' : `${data.average_total_ms} ms`}
          hint="speech in to reply out"
        />
      </section>

      <div className="grid gap-5 lg:grid-cols-2">
        <section aria-label="Live calls" className="flex flex-col gap-2">
          <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Calls
          </h2>
          {!data && <p className="text-sm text-slate-600">Loading…</p>}
          {data?.conversations.length === 0 && (
            <p className="text-sm text-slate-600">No calls yet today.</p>
          )}
          {data?.conversations.map((conversation) => (
            <LiveTranscript key={conversation.id} conversation={conversation} />
          ))}
        </section>

        <div className="flex flex-col gap-5">
          <Diary
            title="Today"
            bookings={data?.today_bookings ?? []}
            now={now}
            changed={changed}
            ready={Boolean(data)}
            empty="Nothing booked today."
          />
          <Diary
            title="Tomorrow"
            bookings={data?.tomorrow_bookings ?? []}
            now={now}
            changed={changed}
            ready={Boolean(data)}
            empty="Nothing booked tomorrow."
          />

          <section aria-label="Callback requests" className="flex flex-col gap-2">
            <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
              Callbacks
            </h2>
            {data?.callbacks.length === 0 && (
              <p className="text-sm text-slate-600">Nobody waiting on a call back.</p>
            )}
            <ul className="flex flex-col gap-2">
              {data?.callbacks.map((callback) => (
                <CallbackCard key={callback.id} callback={callback} />
              ))}
            </ul>
          </section>
        </div>
      </div>

      <footer className="mt-auto pt-4 text-xs text-slate-600">
        Read-only. Staff book and cancel in the clinic's own system — this is a window onto
        the assistant, not a second diary.
      </footer>
    </main>
  )
}

function Diary({
  title,
  bookings,
  now,
  changed,
  ready,
  empty,
}: {
  title: string
  bookings: Booking[]
  now: Date
  changed: Set<number>
  /** False until the overview has actually arrived. */
  ready: boolean
  empty: string
}) {
  return (
    <section aria-label={`${title}'s bookings`} className="flex flex-col gap-2">
      <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
        {title} {ready && <span className="text-slate-600">({bookings.length})</span>}
      </h2>
      {/* "Nothing booked" is a claim about the day. Until the overview has
          landed we do not know it, and saying it anyway is a small lie that
          looks exactly like a real empty diary. */}
      {!ready && <p className="text-sm text-slate-600">Loading…</p>}
      {ready && bookings.length === 0 && <p className="text-sm text-slate-600">{empty}</p>}
      <ul className="flex flex-col gap-1.5">
        {bookings.map((booking) => (
          <BookingCard
            key={booking.id}
            booking={booking}
            now={now}
            highlighted={changed.has(booking.id)}
          />
        ))}
      </ul>
    </section>
  )
}
