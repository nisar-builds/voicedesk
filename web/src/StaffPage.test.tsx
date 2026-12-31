import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { StaffPage } from './StaffPage'
import type { StaffOverview } from './api/staffTypes'

class FakeSocket {
  static instances: FakeSocket[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  url: string
  constructor(url: string) {
    this.url = url
    FakeSocket.instances.push(this)
  }
  close() {
    this.onclose?.()
  }
  static get latest() {
    return FakeSocket.instances[FakeSocket.instances.length - 1]
  }
}

const NOW = new Date('2027-01-06T12:00:00Z')

function booking(over: Partial<StaffOverview['today_bookings'][0]> = {}) {
  return {
    id: 101,
    starts_at: '2027-01-06T12:00:00Z',
    ends_at: '2027-01-06T12:20:00Z',
    when: '5:00 pm',
    day: '2027-01-06',
    service: 'Consultation',
    practitioner: 'Dr Ayesha Khan',
    customer_name: 'Ali Raza',
    phone: '0300 0000001',
    status: 'booked',
    notes: '',
    ...over,
  }
}

const overview: StaffOverview = {
  business: 'Shifa Family Clinic',
  today: '2027-01-06',
  now: '2027-01-06T17:00:00+05:00',
  today_bookings: [booking()],
  tomorrow_bookings: [
    booking({ id: 102, when: '11:00 am', day: '2027-01-07', customer_name: 'Sara Iqbal' }),
  ],
  callbacks: [
    {
      id: 7,
      customer_name: 'Bilal Ahmed',
      phone: '0300 0000009',
      reason: 'Wants to speak to a person about an invoice',
      status: 'open',
      created_at: '2027-01-06T11:00:00Z',
    },
  ],
  conversations: [
    {
      id: 3,
      status: 'active',
      customer_name: 'Ali Raza',
      phone: '0300 0000001',
      language: 'en-US',
      started_at: '2027-01-06T11:58:00Z',
      awaiting_confirmation: true,
      cost_usd: 0.00042,
      turns: [
        { index: 0, role: 'caller', text: 'Anything tomorrow evening?', total_ms: null, cost_usd: 0 },
        {
          index: 1,
          role: 'assistant',
          text: 'I have five o’clock. Shall I confirm?',
          total_ms: 760,
          cost_usd: 0.00042,
        },
      ],
    },
  ],
  cost_usd_today: 0.0123,
  turns_today: 14,
  average_total_ms: 812,
}

function stub(body: unknown = overview, status = 200) {
  const fetchMock = vi.fn(async () =>
    new Response(JSON.stringify(body), {
      status,
      headers: { 'content-type': 'application/json' },
    }),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <StaffPage />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  FakeSocket.instances = []
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.setSystemTime(NOW)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('StaffPage', () => {
  it('names the clinic and the day', async () => {
    stub()
    renderPage()
    expect(await screen.findByText('Shifa Family Clinic')).toBeInTheDocument()
  })

  it('shows today and tomorrow separately', async () => {
    stub()
    renderPage()
    // Wait for data, not for the section: the sections render while loading.
    await screen.findByTestId('booking-101')

    const today = screen.getByRole('region', { name: /today's bookings/i })
    expect(within(today).getByText('Ali Raza')).toBeInTheDocument()

    const tomorrow = screen.getByRole('region', { name: /tomorrow's bookings/i })
    expect(within(tomorrow).getByText('Sara Iqbal')).toBeInTheDocument()
    // Not duplicated across the two lists.
    expect(within(tomorrow).queryByText('Ali Raza')).not.toBeInTheDocument()
  })

  it('marks a booking that is happening right now', async () => {
    stub()
    renderPage()
    const card = await screen.findByTestId('booking-101')
    expect(within(card).getByText(/in progress/i)).toBeInTheDocument()
  })

  it('shows the live transcript and says nothing is booked yet', async () => {
    stub()
    renderPage()
    const call = await screen.findByTestId('conversation-3')
    expect(within(call).getByText(/Anything tomorrow evening\?/)).toBeInTheDocument()
    expect(within(call).getByText(/five o’clock/)).toBeInTheDocument()
    // The confirm-before-act contract, visible to staff too.
    expect(within(call).getByText(/nothing is booked yet/i)).toBeInTheDocument()
  })

  it('lists who is waiting on a call back', async () => {
    stub()
    renderPage()
    const card = await screen.findByTestId('callback-7')
    expect(within(card).getByText('Bilal Ahmed')).toBeInTheDocument()
    expect(within(card).getByText(/about an invoice/i)).toBeInTheDocument()
  })

  it('totals the day: calls, bookings, spend and latency', async () => {
    stub()
    renderPage()
    await screen.findByText('Shifa Family Clinic')
    const tiles = screen.getAllByTestId('stat-tile').map((t) => t.textContent)
    expect(tiles.join(' | ')).toMatch(/On the line.*1/i)
    expect(tiles.join(' | ')).toMatch(/1\.23¢/)
    expect(tiles.join(' | ')).toMatch(/812 ms/)
  })

  it('re-fetches when the feed says something changed', async () => {
    const fetchMock = stub()
    renderPage()
    await screen.findByText('Shifa Family Clinic')
    await waitFor(() => expect(FakeSocket.latest).toBeDefined())
    const before = fetchMock.mock.calls.length

    act(() => FakeSocket.latest.onopen?.())
    act(() =>
      FakeSocket.latest.onmessage?.({
        data: JSON.stringify({ event: 'turn', at: NOW.toISOString(), data: {} }),
      }),
    )

    // The event is a notification, not the data: the page asks the server
    // again rather than patching its own copy.
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(before))
  })

  it('does not re-fetch on a keep-alive ping', async () => {
    const fetchMock = stub()
    renderPage()
    await screen.findByText('Shifa Family Clinic')
    act(() => FakeSocket.latest.onopen?.())
    const before = fetchMock.mock.calls.length

    act(() =>
      FakeSocket.latest.onmessage?.({
        data: JSON.stringify({ event: 'ping', at: NOW.toISOString(), data: {} }),
      }),
    )

    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(fetchMock.mock.calls.length).toBe(before)
  })

  it('shows whether the feed is actually up', async () => {
    stub()
    renderPage()
    await screen.findByText('Shifa Family Clinic')
    expect(screen.getByTestId('feed-status')).toHaveTextContent(/connecting/i)

    act(() => FakeSocket.latest.onopen?.())
    await waitFor(() => expect(screen.getByTestId('feed-status')).toHaveTextContent(/live/i))

    // A dashboard that has quietly lost its socket must not look like a quiet
    // afternoon.
    act(() => FakeSocket.latest.onclose?.())
    await waitFor(() =>
      expect(screen.getByTestId('feed-status')).toHaveTextContent(/reconnecting/i),
    )
  })

  it('shows a zero-millisecond average rather than a dash', async () => {
    // 0 is falsy in JavaScript. An average of 0 ms is a real measurement, and
    // a truthiness check here quietly reports a working pipeline as "no data".
    stub({ ...overview, average_total_ms: 0 })
    renderPage()
    await screen.findByText('Shifa Family Clinic')
    const tiles = screen.getAllByTestId('stat-tile').map((t) => t.textContent)
    expect(tiles.join(' | ')).toMatch(/0 ms/)
    expect(tiles.join(' | ')).not.toMatch(/—/)
  })

  it('offers a way back when the overview cannot be loaded', async () => {
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('Failed to fetch')))
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent(/Is it running/i)
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
  })

  it('says so plainly when there is nothing on', async () => {
    stub({
      ...overview,
      today_bookings: [],
      tomorrow_bookings: [],
      callbacks: [],
      conversations: [],
    })
    renderPage()
    await screen.findByText('Shifa Family Clinic')
    expect(screen.getByText(/nothing booked today/i)).toBeInTheDocument()
    expect(screen.getByText(/nobody waiting on a call back/i)).toBeInTheDocument()
    expect(screen.getByText(/no calls yet today/i)).toBeInTheDocument()
  })
})
