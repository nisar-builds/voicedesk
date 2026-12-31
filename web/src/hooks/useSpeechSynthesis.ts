/**
 * Saying the reply out loud, and saying it again.
 *
 * `SpeechSynthesis` is Baseline and widely available, so unlike recognition
 * this needs no prefix dance. Two wrinkles that do matter:
 *
 *   - `getVoices()` is often empty on first call and fills in later; the
 *     `voiceschanged` event is when to ask again.
 *   - Picking a voice matters for Urdu. Without one the browser reads Urdu
 *     text with an English voice, which is unintelligible.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

export interface SpeechSynthesisState {
  speaking: boolean
  supported: boolean
  /** Speak this text, cancelling anything already queued. */
  speak: (text: string, language?: string | null) => void
  /** Say the last thing again — the replay button. */
  replay: () => void
  cancel: () => void
  /** What was last spoken, so the replay button knows if it has anything to do. */
  lastSpoken: string | null
}

function voiceFor(
  voices: SpeechSynthesisVoice[],
  language: string | null | undefined,
): SpeechSynthesisVoice | undefined {
  if (!language) return undefined
  const wanted = language.toLowerCase()
  const base = wanted.split('-')[0]
  return (
    voices.find((voice) => voice.lang.toLowerCase() === wanted) ??
    voices.find((voice) => voice.lang.toLowerCase().startsWith(`${base}-`)) ??
    voices.find((voice) => voice.lang.toLowerCase() === base)
  )
}

export function useSpeechSynthesis(): SpeechSynthesisState {
  const supported =
    typeof window !== 'undefined' && typeof window.speechSynthesis !== 'undefined'

  const [speaking, setSpeaking] = useState(false)
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([])
  const last = useRef<{ text: string; language: string | null } | null>(null)
  const [lastSpoken, setLastSpoken] = useState<string | null>(null)

  useEffect(() => {
    if (!supported) return
    const load = () => setVoices(window.speechSynthesis.getVoices())
    load()
    // Often empty until this fires, so load twice rather than hope.
    window.speechSynthesis.addEventListener('voiceschanged', load)
    return () => window.speechSynthesis.removeEventListener('voiceschanged', load)
  }, [supported])

  const say = useCallback(
    (text: string, language: string | null | undefined) => {
      if (!supported || !text.trim()) return
      // Cancel first: a queued utterance from the previous turn would
      // otherwise play after this one, answering a question already gone.
      window.speechSynthesis.cancel()

      const utterance = new SpeechSynthesisUtterance(text)
      if (language) utterance.lang = language
      const voice = voiceFor(voices, language)
      if (voice) utterance.voice = voice
      utterance.onstart = () => setSpeaking(true)
      utterance.onend = () => setSpeaking(false)
      utterance.onerror = () => setSpeaking(false)
      window.speechSynthesis.speak(utterance)
    },
    [supported, voices],
  )

  const speak = useCallback(
    (text: string, language: string | null = null) => {
      last.current = { text, language }
      setLastSpoken(text)
      say(text, language)
    },
    [say],
  )

  const replay = useCallback(() => {
    if (last.current) say(last.current.text, last.current.language)
  }, [say])

  const cancel = useCallback(() => {
    if (supported) window.speechSynthesis.cancel()
    setSpeaking(false)
  }, [supported])

  // Stop talking when the page closes, or the voice carries on alone.
  useEffect(() => cancel, [cancel])

  return { speaking, supported, speak, replay, cancel, lastSpoken }
}
