/**
 * Talking to FastAPI.
 *
 * One place that knows the URLs and how a failure is reported, so no component
 * has to. `ApiError` carries the status because the caller page treats the
 * codes differently: a 503 is worth retrying, a 409 means the call has ended,
 * and a 400 from `/voice/turn` is a configuration message meant to be read.
 */

import type { StaffOverview } from './staffTypes'
import type { Conversation, TurnReply } from './types'

export class ApiError extends Error {
  readonly status: number
  readonly detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }

  /** Whether trying the same thing again could plausibly work. */
  get retryable(): boolean {
    return this.status === 503 || this.status === 429 || this.status >= 500
  }
}

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(url, init)
  } catch {
    // fetch only rejects when the request never completed: offline, DNS,
    // the dev server not running. Worth saying so plainly, because the
    // browser's own message for this is "Failed to fetch".
    throw new ApiError(0, 'Could not reach the server. Is it running?')
  }

  if (!response.ok) {
    throw new ApiError(response.status, await readDetail(response))
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

/** FastAPI puts the message in `detail`, which may be a string or a list. */
async function readDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    const detail = body.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      const first = detail[0] as { msg?: string } | undefined
      if (first?.msg) return first.msg
    }
  } catch {
    // Not JSON — fall through to the status text.
  }
  return response.statusText || `Request failed with ${response.status}`
}

const JSON_HEADERS = { 'content-type': 'application/json' }

export function startConversation(options: {
  business?: string
  language?: string
}): Promise<Conversation> {
  return send<Conversation>('/api/conversations', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(options),
  })
}

export function sendTurn(options: {
  conversationId: number
  text: string
  language?: string | null
}): Promise<TurnReply> {
  return send<TurnReply>('/text/turn', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({
      conversation_id: options.conversationId,
      text: options.text,
      language: options.language ?? null,
    }),
  })
}

export function endConversation(conversationId: number): Promise<void> {
  return send<void>(`/api/conversations/${conversationId}/end`, { method: 'POST' })
}

/** Everything the staff page needs on first load. */
export async function getStaffOverview(business?: string): Promise<StaffOverview> {
  const query = business ? `?business=${encodeURIComponent(business)}` : ''
  return send<StaffOverview>(`/api/staff/overview${query}`)
}
