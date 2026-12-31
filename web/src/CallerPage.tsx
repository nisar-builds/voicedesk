/**
 * The caller's screen.
 *
 * One job: hold the button, speak, hear an answer. Everything else on the page
 * exists to make that legible — the level meter so you know it is hearing you,
 * the transcript so you can check what it heard, the replay button because a
 * spoken reply is gone the instant it finishes.
 *
 * The shape of a turn:
 *
 *   hold  -> browser recognition starts, level meter moves
 *   speak -> interim text appears, greyed out
 *   let go -> recognition settles, final text is posted to /text/turn
 *   reply -> appended to the transcript and spoken aloud
 */

import { useMutation, useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'

import { ApiError, endConversation, sendTurn, startConversation } from './api/client'
import type { TranscriptLine, TurnReply } from './api/types'
import { CostBadge } from './components/CostBadge'
import { LevelMeter } from './components/LevelMeter'
import { PrivacyNote } from './components/PrivacyNote'
import { PushToTalkButton } from './components/PushToTalkButton'
import { SupportNotice } from './components/SupportNotice'
import { Transcript } from './components/Transcript'
import { useMicLevel } from './hooks/useMicLevel'
import { useSpeechRecognition } from './hooks/useSpeechRecognition'
import { useSpeechSynthesis } from './hooks/useSpeechSynthesis'

/** Ask the browser for on-device recognition where it is offered. */
const PREFER_LOCAL = false

let lineCounter = 0
const nextId = () => `line-${(lineCounter += 1)}`

export function CallerPage() {
  const [lines, setLines] = useState<TranscriptLine[]>([])
  const [showCost, setShowCost] = useState(false)
  const [language, setLanguage] = useState<'en-US' | 'ur-PK'>('en-US')
  const [typed, setTyped] = useState('')

  const mic = useMicLevel()
  const voice = useSpeechSynthesis()

  // useQuery fetches and caches something the page needs; it runs on mount and
  // hands back loading, error and data without us writing that bookkeeping.
  const call = useQuery({
    queryKey: ['conversation'],
    queryFn: () => startConversation({ language }),
    // One call per visit: refetching would silently start a second one and
    // the caller would lose everything said so far.
    staleTime: Infinity,
    retry: 1,
  })

  const appendLine = useCallback((line: TranscriptLine) => {
    setLines((current) => [...current, line])
  }, [])

  // useMutation is useQuery's counterpart for a request that changes
  // something: it is fired by hand rather than on mount, and tracks whether it
  // is in flight so the button can refuse a second turn.
  const turn = useMutation({
    mutationFn: (text: string) =>
      sendTurn({
        conversationId: call.data!.id,
        text,
        language,
      }),
    onSuccess: (reply: TurnReply) => {
      appendLine({
        id: nextId(),
        role: 'assistant',
        text: reply.reply_text,
        cost: reply.cost,
        toolCalls: reply.tool_calls,
        awaitingConfirmation: reply.awaiting_confirmation,
        degraded: reply.degraded,
      })
      // The default pipeline returns no audio: the browser speaks it.
      if (reply.reply_audio_base64) {
        playBase64(reply.reply_audio_base64, reply.reply_audio_content_type)
      } else {
        voice.speak(reply.reply_text, reply.language ?? language)
      }
    },
    onError: (error: unknown) => {
      const message =
        error instanceof ApiError
          ? error.detail
          : 'Something went wrong sending that.'
      appendLine({ id: nextId(), role: 'assistant', text: message, degraded: 'client' })
    },
  })

  // Passed straight to the hook, which keeps the newest copy in a ref of its
  // own — so this can close over `call.data` and `turn.isPending` freely
  // without the recogniser being rebuilt on every render.
  const submit = useCallback(
    (text: string) => {
      if (!call.data || turn.isPending) return
      appendLine({ id: nextId(), role: 'caller', text })
      turn.mutate(text)
    },
    // `turn` whole, not its members: the mutation object is what the rule
    // can see, and the recogniser keeps its own ref so the extra churn costs
    // nothing.
    [call.data, turn, appendLine],
  )

  const speech = useSpeechRecognition({
    lang: language,
    preferLocal: PREFER_LOCAL,
    onResult: submit,
  })

  const hold = useCallback(() => {
    void mic.start()
    voice.cancel() // Stop the previous reply, or it talks over the caller.
    speech.start()
  }, [mic, voice, speech])

  const release = useCallback(() => {
    speech.stop()
    mic.stop()
  }, [speech, mic])

  // Hang up on the way out, so a half-finished proposal is not left pending.
  useEffect(() => {
    const id = call.data?.id
    if (!id) return
    const hangUp = () => {
      // keepalive lets the request outlive the page.
      navigator.sendBeacon?.(`/api/conversations/${id}/end`)
    }
    window.addEventListener('pagehide', hangUp)
    return () => window.removeEventListener('pagehide', hangUp)
  }, [call.data?.id])

  const shown: TranscriptLine[] = speech.interim
    ? [...lines, { id: 'interim', role: 'caller', text: speech.interim, interim: true }]
    : lines

  const blocked = !speech.supported || mic.permission === 'denied'
  const notice = speech.error || mic.error

  return (
    <main className="mx-auto flex min-h-screen w-full max-w-2xl flex-col gap-5 px-4 py-8">
      <header className="flex items-baseline justify-between">
        <div>
          <h1 className="text-xl font-semibold text-slate-100">VoiceDesk</h1>
          <p className="text-sm text-slate-400">
            {call.isPending && 'Connecting…'}
            {call.isError && 'Could not reach the clinic.'}
            {call.data && `Booking line — ${call.data.business}`}
          </p>
        </div>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-400">
          <input
            type="checkbox"
            checked={showCost}
            onChange={(event) => setShowCost(event.target.checked)}
            className="accent-sky-500"
          />
          Show latency &amp; cost
        </label>
      </header>

      <SupportNotice supported={speech.supported} />

      {call.isError && (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200"
        >
          <p>{(call.error as ApiError)?.detail ?? 'The clinic is not answering.'}</p>
          <button
            type="button"
            onClick={() => void call.refetch()}
            className="mt-2 rounded bg-rose-500/20 px-3 py-1 text-xs font-medium hover:bg-rose-500/30"
          >
            Try again
          </button>
        </div>
      )}

      <section className="min-h-[40vh] flex-1 rounded-xl bg-slate-900/50 p-4">
        <Transcript lines={shown} showCost={showCost} />
      </section>

      {notice && (
        <p role="status" className="text-center text-sm text-amber-300">
          {notice}
        </p>
      )}

      <section className="flex flex-col items-center gap-3">
        <LevelMeter level={mic.level} active={speech.status === 'listening'} />

        <PushToTalkButton
          onStart={hold}
          onStop={release}
          listening={speech.status === 'listening'}
          busy={turn.isPending}
          disabled={blocked || !call.data}
        />

        <div className="flex h-6 items-center gap-3">
          {turn.isPending && <span className="text-xs text-slate-400">Thinking…</span>}
          {voice.lastSpoken && !turn.isPending && (
            <button
              type="button"
              onClick={voice.replay}
              className="rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-300 hover:border-slate-500"
            >
              {voice.speaking ? 'Speaking…' : 'Play again'}
            </button>
          )}
        </div>

        {/* Typing is the fallback when recognition is unavailable, and the
            only way to use this page in a browser without it. */}
        <form
          className="flex w-full gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            const text = typed.trim()
            if (!text) return
            setTyped('')
            submit(text)
          }}
        >
          <input
            type="text"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            placeholder="…or type it instead"
            aria-label="Type your message"
            disabled={!call.data || turn.isPending}
            className="flex-1 rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-sky-500 focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={!typed.trim() || !call.data || turn.isPending}
            className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
          >
            Send
          </button>
        </form>

        <div className="flex items-center gap-3 text-xs text-slate-500">
          <label className="flex items-center gap-1.5">
            Language
            <select
              value={language}
              onChange={(event) => setLanguage(event.target.value as 'en-US' | 'ur-PK')}
              className="rounded border border-slate-700 bg-slate-900 px-2 py-1 text-slate-300"
            >
              <option value="en-US">English</option>
              <option value="ur-PK">اردو</option>
            </select>
          </label>
          {call.data && (
            <button
              type="button"
              onClick={() => void endConversation(call.data.id).then(() => call.refetch())}
              className="underline hover:text-slate-300"
            >
              Start over
            </button>
          )}
        </div>

        <PrivacyNote local={PREFER_LOCAL} />

        {showCost && turn.data && (
          <div className="w-full rounded-lg bg-slate-900/60 p-3">
            <p className="mb-1 text-xs font-medium text-slate-400">Last turn</p>
            <CostBadge cost={turn.data.cost} />
            <p className="mt-1 font-mono text-[10px] text-slate-600">
              {turn.data.model}
            </p>
          </div>
        )}
      </section>
    </main>
  )
}

/** Play audio a server-side voice produced, for the OpenAI TTS swap. */
function playBase64(base64: string, contentType: string | null) {
  const audio = new Audio(`data:${contentType ?? 'audio/mpeg'};base64,${base64}`)
  void audio.play().catch(() => {
    // Autoplay can be refused until the page has been interacted with. The
    // caller has just held a button, so this is rare — and the transcript
    // still shows the reply.
  })
}
