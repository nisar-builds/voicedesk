import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { staffSocketUrl, useStaffFeed } from './useStaffFeed'

/** A WebSocket stand-in that lets a test drive both ends. */
class FakeSocket {
  static instances: FakeSocket[] = []
  url: string
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  closed = false

  constructor(url: string) {
    this.url = url
    FakeSocket.instances.push(this)
  }

  close() {
    this.closed = true
    this.onclose?.()
  }

  // --- test-side helpers ---
  open() {
    this.onopen?.()
  }
  deliver(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) })
  }
  deliverRaw(data: string) {
    this.onmessage?.({ data })
  }
  dropFromServer() {
    this.onclose?.()
  }

  static get latest() {
    return FakeSocket.instances[FakeSocket.instances.length - 1]
  }
}

beforeEach(() => {
  FakeSocket.instances = []
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('location', { protocol: 'http:', host: 'localhost:5173' })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('staffSocketUrl', () => {
  it('matches the page scheme so a https page does not open an insecure socket', () => {
    expect(staffSocketUrl({ protocol: 'http:', host: 'localhost:5173' })).toBe(
      'ws://localhost:5173/ws/staff',
    )
    expect(staffSocketUrl({ protocol: 'https:', host: 'clinic.example' })).toBe(
      'wss://clinic.example/ws/staff',
    )
  })
})

describe('useStaffFeed', () => {
  it('connects on mount and reports when it is live', async () => {
    const { result } = renderHook(() => useStaffFeed())
    expect(result.current.status).toBe('connecting')
    expect(FakeSocket.latest.url).toMatch(/\/ws\/staff$/)

    act(() => FakeSocket.latest.open())
    await waitFor(() => expect(result.current.status).toBe('live'))
  })

  it('passes events on and counts them', async () => {
    const seen: string[] = []
    const { result } = renderHook(() => useStaffFeed((e) => seen.push(e.event)))
    act(() => FakeSocket.latest.open())

    act(() =>
      FakeSocket.latest.deliver({ event: 'turn', at: '2027-01-06T12:00:00Z', data: { id: 1 } }),
    )
    await waitFor(() => expect(result.current.eventCount).toBe(1))
    expect(result.current.lastEvent?.event).toBe('turn')
    expect(seen).toEqual(['turn'])
  })

  it('treats a ping as proof of life, not as news', async () => {
    const seen: string[] = []
    const { result } = renderHook(() => useStaffFeed((e) => seen.push(e.event)))
    act(() => FakeSocket.latest.open())

    act(() => FakeSocket.latest.deliver({ event: 'ping', at: '2027-01-06T12:00:00Z', data: {} }))

    // The clock moves — so staff can see the feed is alive — but nothing
    // downstream is told to re-fetch.
    await waitFor(() => expect(result.current.lastMessageAt).not.toBeNull())
    expect(result.current.eventCount).toBe(0)
    expect(seen).toEqual([])
  })

  it('survives a frame it cannot parse', async () => {
    const { result } = renderHook(() => useStaffFeed())
    act(() => FakeSocket.latest.open())
    act(() => FakeSocket.latest.deliverRaw('not json'))

    expect(result.current.eventCount).toBe(0)
    expect(result.current.status).toBe('live')
  })

  it('reconnects with backoff when the server drops it', async () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useStaffFeed())
    act(() => FakeSocket.latest.open())
    expect(FakeSocket.instances).toHaveLength(1)

    act(() => FakeSocket.latest.dropFromServer())
    expect(result.current.status).toBe('reconnecting')

    // First retry is quick.
    act(() => void vi.advanceTimersByTime(500))
    expect(FakeSocket.instances).toHaveLength(2)

    // The second waits longer than the first, rather than hammering a server
    // that is probably still restarting.
    act(() => FakeSocket.latest.dropFromServer())
    act(() => void vi.advanceTimersByTime(500))
    expect(FakeSocket.instances).toHaveLength(2)
    act(() => void vi.advanceTimersByTime(500))
    expect(FakeSocket.instances).toHaveLength(3)
  })

  it('does not reconnect after the page unmounts', () => {
    vi.useFakeTimers()
    const { unmount } = renderHook(() => useStaffFeed())
    act(() => FakeSocket.latest.open())

    unmount()
    expect(FakeSocket.instances[0].closed).toBe(true)

    // Unmounting closes the socket, which fires onclose — the one path that
    // would otherwise schedule a reconnect for a page that no longer exists.
    act(() => void vi.advanceTimersByTime(30_000))
    expect(FakeSocket.instances).toHaveLength(1)
  })

  it('says offline rather than throwing where there is no WebSocket', () => {
    vi.stubGlobal('WebSocket', undefined)
    const { result } = renderHook(() => useStaffFeed())
    expect(result.current.status).toBe('offline')
  })
})
