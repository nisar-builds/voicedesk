import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, endConversation, sendTurn, startConversation } from './client'

function respond(status: number, body: unknown) {
  return Promise.resolve(
    new Response(status === 204 ? null : JSON.stringify(body), {
      status,
      headers: { 'content-type': 'application/json' },
    }),
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('the API client', () => {
  it('opens a call and returns how the pipeline is wired', async () => {
    const fetchMock = vi.fn((_url: string, _init?: RequestInit) =>
      respond(201, { id: 7, business: 'clinic' }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const call = await startConversation({ business: 'clinic', language: 'en-US' })
    expect(call.id).toBe(7)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/conversations')
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({
      business: 'clinic',
      language: 'en-US',
    })
  })

  it('posts a turn with the names the backend expects', async () => {
    const fetchMock = vi.fn((_url: string, _init?: RequestInit) =>
      respond(200, { reply_text: 'Hello.' }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await sendTurn({ conversationId: 7, text: 'Hi', language: 'ur-PK' })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/text/turn')
    // snake_case: the Python side does not get renamed to suit the client.
    expect(JSON.parse(init?.body as string)).toEqual({
      conversation_id: 7,
      text: 'Hi',
      language: 'ur-PK',
    })
  })

  it('carries the status, because the page treats the codes differently', async () => {
    vi.stubGlobal('fetch', () => respond(409, { detail: 'conversation 7 has ended' }))
    const failure = await sendTurn({ conversationId: 7, text: 'Hi' }).catch((e) => e)
    expect(failure).toBeInstanceOf(ApiError)
    expect(failure.status).toBe(409)
    expect(failure.detail).toBe('conversation 7 has ended')
    expect(failure.retryable).toBe(false)
  })

  it('knows a 503 is worth another go', async () => {
    vi.stubGlobal('fetch', () => respond(503, { detail: 'temporarily unavailable' }))
    const failure = await sendTurn({ conversationId: 7, text: 'Hi' }).catch((e) => e)
    expect(failure.retryable).toBe(true)
  })

  it('reads FastAPI validation errors, which are a list not a string', async () => {
    vi.stubGlobal('fetch', () =>
      respond(422, { detail: [{ msg: 'String should have at least 1 character' }] }),
    )
    const failure = await sendTurn({ conversationId: 7, text: '' }).catch((e) => e)
    expect(failure.detail).toMatch(/at least 1 character/)
  })

  it('says the server is unreachable rather than "Failed to fetch"', async () => {
    vi.stubGlobal('fetch', () => Promise.reject(new TypeError('Failed to fetch')))
    const failure = await startConversation({}).catch((e) => e)
    expect(failure.status).toBe(0)
    expect(failure.detail).toMatch(/Is it running/)
  })

  it('handles the 204 from hanging up', async () => {
    vi.stubGlobal('fetch', () => respond(204, null))
    await expect(endConversation(7)).resolves.toBeUndefined()
  })
})
