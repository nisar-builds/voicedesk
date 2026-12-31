/**
 * The shapes the backend sends.
 *
 * Hand-written to mirror `app/api/schemas.py`. They could be generated from
 * the OpenAPI schema, and on a bigger project they should be — but there are
 * six of them, and a generator is one more thing to run before the types are
 * right.
 */

export interface Conversation {
  id: number
  business: string
  status: 'active' | 'ended'
  language: string | null
  llm_provider: string
  model: string
  /** Whether the server returns audio, or the browser must speak the reply. */
  tts_provider: string
  /** Whether `/voice/turn` will accept a recording from this deployment. */
  stt_accepts_audio: boolean
  started_at: string
}

export interface ToolCall {
  tool: string
  /** executed | previewed | confirmed | discarded | refused */
  decision: string
  ok: boolean
  code: string
  booking_id: number | null
}

export interface TurnCost {
  input_tokens: number
  output_tokens: number
  cache_read_tokens: number
  cache_write_tokens: number
  usd: number
  stt_ms: number
  llm_ms: number
  tts_ms: number
  total_ms: number
}

export interface TurnReply {
  conversation_id: number
  caller_text: string
  reply_text: string
  /** Only when a server-side voice produced audio. Null on the browser path. */
  reply_audio_base64: string | null
  reply_audio_content_type: string | null
  spoken_by: string
  language: string | null
  awaiting_confirmation: boolean
  tool_calls: ToolCall[]
  cost: TurnCost
  model: string
  /** Set when the model refused, the provider failed, or the loop was cut off. */
  degraded: string | null
}

/** One line of the on-screen conversation. */
export interface TranscriptLine {
  id: string
  role: 'caller' | 'assistant'
  text: string
  /** Still being recognised — shown greyed out, replaced when final. */
  interim?: boolean
  cost?: TurnCost
  toolCalls?: ToolCall[]
  awaitingConfirmation?: boolean
  degraded?: string | null
}
