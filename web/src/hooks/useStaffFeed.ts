/**
 * The staff page's live connection.
 *
 * One WebSocket, reconnecting with backoff, surfacing two things: the last
 * event that arrived, and whether the socket is actually up. The second
 * matters as much as the first — a dashboard that has quietly lost its
 * connection looks exactly like a quiet afternoon.
 *
 * What this hook deliberately does *not* do is apply events to local state.
 * It reports that something changed and the page re-fetches. A socket that
 * patches its own copy of the data drifts out of sync the first time an event
 * is dropped, and stays wrong until someone reloads.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import type { FeedEvent, FeedStatus } from '../api/staffTypes'

const RECONNECT_BASE_MS = 500
const RECONNECT_MAX_MS = 10_000

/** `/ws/staff` on the same origin, ws:// or wss:// to match the page. */
export function staffSocketUrl(location: { protocol: string; host: string }): string {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${scheme}//${location.host}/ws/staff`
}

export interface StaffFeed {
  status: FeedStatus
  /** The most recent event, or null before the first one. */
  lastEvent: FeedEvent | null
  /** How many events have arrived — lets an effect re-run on a repeat event. */
  eventCount: number
  /** Null until the first ping or event. */
  lastMessageAt: Date | null
}

export function useStaffFeed(onEvent?: (event: FeedEvent) => void): StaffFeed {
  const [status, setStatus] = useState<FeedStatus>('connecting')
  const [lastEvent, setLastEvent] = useState<FeedEvent | null>(null)
  const [eventCount, setEventCount] = useState(0)
  const [lastMessageAt, setLastMessageAt] = useState<Date | null>(null)

  // Same trick as the speech hook: keep the newest callback without making
  // the socket depend on it, or every render would reconnect.
  const onEventRef = useRef(onEvent)
  useEffect(() => {
    onEventRef.current = onEvent
  }, [onEvent])

  const socketRef = useRef<WebSocket | null>(null)
  const retriesRef = useRef(0)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const closedRef = useRef(false)
  // Reconnecting means calling `connect` from inside `connect`. Going through
  // a ref keeps that honest: the callback never has to capture itself while
  // it is still being defined.
  const connectRef = useRef<() => void>(() => {})

  const connect = useCallback(() => {
    if (closedRef.current) return
    if (typeof WebSocket === 'undefined') {
      setStatus('offline')
      return
    }

    let socket: WebSocket
    try {
      socket = new WebSocket(staffSocketUrl(window.location))
    } catch {
      setStatus('offline')
      return
    }
    socketRef.current = socket

    socket.onopen = () => {
      retriesRef.current = 0
      setStatus('live')
    }

    socket.onmessage = (message) => {
      setLastMessageAt(new Date())
      let event: FeedEvent
      try {
        event = JSON.parse(String(message.data)) as FeedEvent
      } catch {
        // A frame we cannot read is not worth tearing the connection down for.
        return
      }
      // A ping is proof of life, not news. It updates the clock above and
      // nothing else, so the page does not re-fetch every twenty seconds.
      if (event.event === 'ping') return
      setLastEvent(event)
      setEventCount((n) => n + 1)
      onEventRef.current?.(event)
    }

    socket.onerror = () => {
      // Always followed by onclose, which is where reconnection is handled.
    }

    socket.onclose = () => {
      socketRef.current = null
      if (closedRef.current) return
      setStatus('reconnecting')
      const wait = Math.min(RECONNECT_BASE_MS * 2 ** retriesRef.current, RECONNECT_MAX_MS)
      retriesRef.current += 1
      timerRef.current = setTimeout(() => connectRef.current(), wait)
    }
  }, [])

  useEffect(() => {
    connectRef.current = connect
  }, [connect])

  useEffect(() => {
    closedRef.current = false
    // Opening the socket is the external system this effect exists to
    // synchronise with — the rule's own stated exception. The only
    // synchronous setState it can reach is the "no WebSocket here" path,
    // which has nowhere else to be reported from.
    // eslint-disable-next-line react/set-state-in-effect
    connect()
    return () => {
      // Shut down in an order that cannot trigger a reconnect: mark closed
      // first, so the onclose handler that React's unmount provokes does
      // nothing.
      closedRef.current = true
      if (timerRef.current) clearTimeout(timerRef.current)
      socketRef.current?.close()
      socketRef.current = null
    }
  }, [connect])

  return { status, lastEvent, eventCount, lastMessageAt }
}
