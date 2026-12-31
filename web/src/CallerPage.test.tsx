/**
 * The caller page, end to end against a stubbed backend.
 *
 * These drive the page through the **typing** fallback rather than the
 * push-to-talk button, for two reasons: the button is the component left for
 * you to write, and jsdom has no speech recognition anyway. Both paths funnel
 * into the same submit, so this covers the turn, and it will keep passing
 * unchanged once the button is yours and working.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { CallerPage } from './CallerPage'
import type { TurnReply } from './api/types'

const conversation = {
  id: 1,
  business: 'clinic',
  status: 'active',
  language: 'en-US',
  llm_provider: 'claude',
  model: 'claude-haiku-5-5',
  tts_provider: 'browser',
  stt_accepts_audio: false,
  started_at: '2027-01-06T05:00:00Z',
}

const reply: TurnReply = {
  conversation_id: 1,
  caller_text: 'Anything tomorrow evening?',
  reply_text: 'I have five o’clock. Shall I book it?',
  reply_audio_base64: null,
  reply_audio_content_type: null,
  spoken_by: 'browser',
  language: 'en-US',
  awaiting_confirmation: false,
  tool_calls: [
    { tool: 'check_slots', decision: 'executed', ok: true, code: 'ok', booking_id: null },
  ],
  cost: {
    input_tokens: 1200,
    output_tokens: 40,
    cache_read_tokens: 0,
    cache_write_tokens: 0,
    usd: 0.00028,
    stt_ms: 0,
    llm_ms: 740,
    tts_ms: 0,
    total_ms: 762,
  },
  model: 'claude-haiku-5-5',
  degraded: null,
}

function json(status: number, body: unknown) {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

/** Routes by URL, so a test only has to describe the turn it cares about. */
function stubBackend(turn: (body: unknown) => Response) {
  const fetchMock = vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = String(url)
    if (path === '/api/conversations') return json(201, conversation)
    if (path === '/text/turn') return turn(JSON.parse(String(init?.body)))
    if (path.endsWith('/end')) return json(204, null)
    throw new Error(`unexpected request to ${path}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return render(
    <QueryClientProvider client={client}>
      <CallerPage />
    </QueryClientProvider>,
  )
}

/** Say something through the typing fallback. */
async function say(user: ReturnType<typeof userEvent.setup>, text: string) {
  const box = screen.getByLabelText(/type your message/i)
  await user.type(box, text)
  await user.click(screen.getByRole('button', { name: /^send$/i }))
}

beforeEach(() => {
  vi.stubGlobal('speechSynthesis', undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('CallerPage', () => {
  it('opens a call and names the business', async () => {
    stubBackend(() => json(200, reply))
    renderPage()
    await waitFor(() =>
      expect(screen.getByText(/booking line — clinic/i)).toBeInTheDocument(),
    )
  })

  it('shows what the caller said and what came back', async () => {
    const user = userEvent.setup()
    stubBackend(() => json(200, reply))
    renderPage()
    await screen.findByText(/booking line/i)

    await say(user, 'Anything tomorrow evening?')

    expect(await screen.findByText('Anything tomorrow evening?')).toBeInTheDocument()
    expect(
      await screen.findByText('I have five o’clock. Shall I book it?'),
    ).toBeInTheDocument()
  })

  it('tells the caller plainly when nothing has been booked yet', async () => {
    const user = userEvent.setup()
    stubBackend(() =>
      json(200, {
        ...reply,
        reply_text: 'A consultation at five tomorrow. Shall I confirm?',
        awaiting_confirmation: true,
        tool_calls: [
          {
            tool: 'book_appointment',
            decision: 'previewed',
            ok: true,
            code: 'awaiting_confirmation',
            booking_id: null,
          },
        ],
      }),
    )
    renderPage()
    await screen.findByText(/booking line/i)

    await say(user, 'Book me in for five tomorrow')

    // The confirm-before-act contract has to be visible, not just true.
    expect(await screen.findByText(/nothing has been booked yet/i)).toBeInTheDocument()
    expect(screen.getByText('book_appointment:previewed')).toBeInTheDocument()
  })

  it('keeps cost out of the way until asked', async () => {
    const user = userEvent.setup()
    stubBackend(() => json(200, reply))
    renderPage()
    await screen.findByText(/booking line/i)
    await say(user, 'Hello')
    await screen.findByText(/five o’clock/)

    expect(screen.queryByTestId('cost-badge')).not.toBeInTheDocument()
    await user.click(screen.getByLabelText(/show latency/i))
    expect(screen.getAllByTestId('cost-badge').length).toBeGreaterThan(0)
  })

  it('will not send an empty message', async () => {
    const fetchMock = stubBackend(() => json(200, reply))
    renderPage()
    await screen.findByText(/booking line/i)
    // Nothing typed, so Send is disabled and nothing is billed.
    expect(screen.getByRole('button', { name: /^send$/i })).toBeDisabled()
    expect(fetchMock.mock.calls.filter(([u]) => String(u) === '/text/turn')).toHaveLength(0)
  })

  it('shows the server’s own message when a turn is refused', async () => {
    const user = userEvent.setup()
    stubBackend(() => json(409, { detail: 'conversation 1 has ended' }))
    renderPage()
    await screen.findByText(/booking line/i)

    await say(user, 'Still there?')
    expect(await screen.findByText(/conversation 1 has ended/i)).toBeInTheDocument()
  })

  it('reports a degraded turn rather than pretending it worked', async () => {
    const user = userEvent.setup()
    stubBackend(() =>
      json(200, {
        ...reply,
        reply_text: 'Sorry, I’m having trouble on my end.',
        degraded: 'provider_error: 502 upstream',
        tool_calls: [],
      }),
    )
    renderPage()
    await screen.findByText(/booking line/i)

    await say(user, 'Hello?')
    expect(await screen.findByText(/having trouble/i)).toBeInTheDocument()
    expect(screen.getByText(/went wrong on our side/i)).toBeInTheDocument()
  })

  it('offers a way back when the clinic cannot be reached at all', async () => {
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('Failed to fetch')))
    renderPage()
    // By text, not by role: the unsupported-browser notice is also an alert,
    // and in jsdom both are on screen at once. The wait is longer than the
    // default because opening a call retries once before giving up, which is
    // the behaviour we want — a flaky first connection should not end the call.
    expect(
      await screen.findByText(/Is it running/i, {}, { timeout: 4000 }),
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument()
  })

  it('offers typing when the browser cannot recognise speech', async () => {
    // jsdom has no SpeechRecognition, which is exactly the unsupported case.
    stubBackend(() => json(200, reply))
    renderPage()
    await screen.findByText(/booking line/i)
    expect(screen.getByText(/cannot recognise speech/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/type your message/i)).toBeEnabled()
  })

  it('is honest about where the audio goes', async () => {
    stubBackend(() => json(200, reply))
    renderPage()
    await screen.findByText(/booking line/i)
    // Not "your voice never leaves your device" — that would be false.
    expect(screen.getByText(/no audio reaches this server/i)).toBeInTheDocument()
    expect(screen.getByText(/its own recognition service/i)).toBeInTheDocument()
  })

  it('sends the chosen language with the turn', async () => {
    const user = userEvent.setup()
    const fetchMock = stubBackend(() => json(200, reply))
    renderPage()
    await screen.findByText(/booking line/i)

    await user.selectOptions(screen.getByLabelText(/language/i), 'ur-PK')
    await say(user, 'Aap kitne baje khulte hain?')

    await waitFor(() => {
      const turn = fetchMock.mock.calls.find(([u]) => String(u) === '/text/turn')
      expect(turn).toBeDefined()
      const body = JSON.parse(String((turn![1] as RequestInit).body)) as { language: string }
      expect(body.language).toBe('ur-PK')
    })
  })
})
