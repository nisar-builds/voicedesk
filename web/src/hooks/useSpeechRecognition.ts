/**
 * The browser's own speech recognition, wrapped in something React can use.
 *
 * Written against the MDN reference. Four things about this API shape the
 * code, and none of them are obvious:
 *
 *   1. There are two spellings. `SpeechRecognition` is Chrome 139+, Edge and
 *      Firefox 160+; `webkitSpeechRecognition` is still the only spelling on
 *      Safari. Feature-detect both.
 *   2. Audio usually goes to the browser vendor's service. MDN: "Your audio is
 *      sent to a web service for recognition processing". `processLocally`
 *      asks for on-device instead, and `available()`/`install()` manage the
 *      language pack. None of it reaches the VoiceDesk server either way.
 *   3. `results` is a live list, not a stream of deltas. Final results pile up
 *      and never change; interim ones can be overwritten or disappear. So the
 *      transcript is rebuilt from the whole list each time rather than
 *      appended to.
 *   4. `stop()` tries to return a result from what it heard; `abort()` throws
 *      it away. Releasing push-to-talk means `stop()`.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

export type RecognitionStatus = 'unsupported' | 'idle' | 'listening' | 'error'

export interface SpeechRecognitionState {
  status: RecognitionStatus
  /** Everything recognised and final so far in this utterance. */
  transcript: string
  /** The current best guess, still being revised. */
  interim: string
  /** A sentence worth showing the caller, not a raw error code. */
  error: string | null
  supported: boolean
  start: () => void
  stop: () => void
  reset: () => void
}

export interface UseSpeechRecognitionOptions {
  lang?: string
  /** Called once with the final text when an utterance finishes. */
  onResult?: (text: string) => void
  /** Ask for on-device recognition. Chrome 139+ desktop; ignored elsewhere. */
  preferLocal?: boolean
}

/** Is recognition available at all? Safe to call during render. */
export function recognitionConstructor() {
  if (typeof window === 'undefined') return undefined
  return window.SpeechRecognition ?? window.webkitSpeechRecognition
}

/**
 * Turn an error code into something a person can act on.
 *
 * The codes are a closed set (`SpeechRecognitionErrorCode` in lib.dom), and
 * most of them mean something the caller can fix, so showing "not-allowed"
 * would be throwing that away.
 */
export function describeError(code: SpeechRecognitionErrorCode | string): string {
  switch (code) {
    case 'not-allowed':
      return 'The microphone is blocked. Allow it in your browser’s address bar, then try again.'
    case 'service-not-allowed':
      return 'Your browser would not allow its speech service. Try Chrome, Edge or Safari.'
    case 'audio-capture':
      return 'No microphone was found. Check it is plugged in and not in use elsewhere.'
    case 'no-speech':
      return 'I did not hear anything. Hold the button and speak after the beep.'
    case 'network':
      return 'The speech service could not be reached. Check your connection.'
    case 'language-not-supported':
      return 'This browser cannot recognise that language.'
    case 'phrases-not-supported':
      return 'This browser does not support the word list we asked for.'
    case 'aborted':
      // Normal when the caller releases the button or starts again.
      return ''
    default:
      return 'Speech recognition stopped unexpectedly. Please try again.'
  }
}

export function useSpeechRecognition(
  options: UseSpeechRecognitionOptions = {},
): SpeechRecognitionState {
  const { lang = 'en-US', onResult, preferLocal = false } = options

  const supported = recognitionConstructor() !== undefined
  const [status, setStatus] = useState<RecognitionStatus>(
    supported ? 'idle' : 'unsupported',
  )
  const [transcript, setTranscript] = useState('')
  const [interim, setInterim] = useState('')
  const [error, setError] = useState<string | null>(null)

  // The recogniser object itself is not state: changing it should never
  // re-render, and React must not treat it as a value to compare. A ref is a
  // mutable box whose `.current` survives re-renders and never triggers one.
  const recognition = useRef<SpeechRecognition | null>(null)
  // Kept in a ref so the event handlers always see the newest callback
  // without having to tear down and rebuild the recogniser each render.
  // Assigned in an effect rather than during render: mutating a ref while
  // rendering is not safe under concurrent rendering, and React will warn.
  const onResultRef = useRef(onResult)
  useEffect(() => {
    onResultRef.current = onResult
  }, [onResult])

  useEffect(() => {
    const Recognition = recognitionConstructor()
    if (!Recognition) return

    const instance = new Recognition()
    instance.lang = lang
    instance.continuous = false
    instance.interimResults = true
    instance.maxAlternatives = 1
    if (preferLocal) {
      // Best effort: on a browser that ignores it this is simply false.
      instance.processLocally = true
    }

    instance.onstart = () => {
      setStatus('listening')
      setError(null)
    }

    instance.onresult = (event) => {
      // Rebuilt from the whole list, because interim entries are revised in
      // place and can even be removed. Appending would duplicate words.
      let settled = ''
      let pending = ''
      for (let i = 0; i < event.results.length; i += 1) {
        const result = event.results[i]
        const text = result[0]?.transcript ?? ''
        if (result.isFinal) settled += text
        else pending += text
      }
      setTranscript(settled)
      setInterim(pending)
    }

    instance.onnomatch = () => {
      setError('I could not make that out. Could you say it again?')
    }

    instance.onerror = (event) => {
      const message = describeError(event.error)
      if (message) {
        setError(message)
        setStatus('error')
      }
    }

    instance.onend = () => {
      setStatus((current) => (current === 'error' ? current : 'idle'))
      setInterim('')
      // Read from state via the updater so this does not need `transcript` in
      // the dependency list, which would rebuild the recogniser every word.
      setTranscript((finalText) => {
        const trimmed = finalText.trim()
        if (trimmed) onResultRef.current?.(trimmed)
        return finalText
      })
    }

    recognition.current = instance
    return () => {
      instance.onstart = null
      instance.onresult = null
      instance.onnomatch = null
      instance.onerror = null
      instance.onend = null
      instance.abort()
      recognition.current = null
    }
  }, [lang, preferLocal])

  const start = useCallback(() => {
    const instance = recognition.current
    if (!instance) return
    setTranscript('')
    setInterim('')
    setError(null)
    try {
      instance.start()
    } catch {
      // start() throws InvalidStateError if it is already running. Harmless:
      // the caller pressed twice, and it is already listening.
    }
  }, [])

  const stop = useCallback(() => {
    // stop(), not abort(): the caller has finished speaking and we want the
    // words they just said.
    recognition.current?.stop()
  }, [])

  const reset = useCallback(() => {
    setTranscript('')
    setInterim('')
    setError(null)
  }, [])

  return { status, transcript, interim, error, supported, start, stop, reset }
}
