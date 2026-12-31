/**
 * The recognition hook, against a fake SpeechRecognition.
 *
 * jsdom has no Web Speech API, so these install a stand-in on `window` that
 * behaves the way MDN documents: a live `results` list where final entries
 * accumulate and interim ones are revised in place. That behaviour is the
 * whole reason the hook rebuilds the transcript instead of appending to it,
 * so a fake that streamed deltas would test the wrong thing.
 */

import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { describeError, useSpeechRecognition } from './useSpeechRecognition'

/** Shaped like a SpeechRecognitionResultList: indexable, with isFinal. */
function resultList(entries: Array<{ text: string; final: boolean }>) {
  const results = entries.map((entry) => {
    const result = [{ transcript: entry.text, confidence: 0.9 }] as unknown as
      SpeechRecognitionResult
    Object.defineProperty(result, 'isFinal', { value: entry.final })
    return result
  })
  return Object.assign(results, { length: results.length, item: (i: number) => results[i] })
}

class FakeRecognition implements Partial<SpeechRecognition> {
  static instances: FakeRecognition[] = []

  lang = ''
  continuous = false
  interimResults = false
  maxAlternatives = 1
  processLocally = false
  started = 0
  stopped = 0
  aborted = 0

  onstart: ((ev: Event) => unknown) | null = null
  onresult: ((ev: SpeechRecognitionEvent) => unknown) | null = null
  onnomatch: ((ev: SpeechRecognitionEvent) => unknown) | null = null
  onerror: ((ev: SpeechRecognitionErrorEvent) => unknown) | null = null
  onend: ((ev: Event) => unknown) | null = null

  constructor() {
    FakeRecognition.instances.push(this)
  }

  start() {
    this.started += 1
    this.onstart?.(new Event('start'))
  }

  stop() {
    this.stopped += 1
  }

  abort() {
    this.aborted += 1
  }

  // -- helpers the tests drive it with --------------------------------------

  emit(entries: Array<{ text: string; final: boolean }>) {
    this.onresult?.({
      resultIndex: 0,
      results: resultList(entries),
    } as unknown as SpeechRecognitionEvent)
  }

  fail(code: SpeechRecognitionErrorCode) {
    this.onerror?.({ error: code, message: '' } as SpeechRecognitionErrorEvent)
  }

  finish() {
    this.onend?.(new Event('end'))
  }
}

beforeEach(() => {
  FakeRecognition.instances = []
  window.SpeechRecognition = FakeRecognition as unknown as typeof window.SpeechRecognition
})

afterEach(() => {
  delete window.SpeechRecognition
  delete window.webkitSpeechRecognition
})

const latest = () => FakeRecognition.instances.at(-1)!

describe('useSpeechRecognition', () => {
  it('reports support when a constructor exists', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    expect(result.current.supported).toBe(true)
    expect(result.current.status).toBe('idle')
  })

  it('finds the webkit-prefixed constructor, which is all Safari has', () => {
    delete window.SpeechRecognition
    window.webkitSpeechRecognition =
      FakeRecognition as unknown as typeof window.webkitSpeechRecognition
    const { result } = renderHook(() => useSpeechRecognition())
    expect(result.current.supported).toBe(true)
  })

  it('reports no support when neither spelling is there', () => {
    delete window.SpeechRecognition
    const { result } = renderHook(() => useSpeechRecognition())
    expect(result.current.supported).toBe(false)
    expect(result.current.status).toBe('unsupported')
  })

  it('configures the recogniser for one short utterance', () => {
    renderHook(() => useSpeechRecognition({ lang: 'ur-PK' }))
    const instance = latest()
    expect(instance.lang).toBe('ur-PK')
    // Push-to-talk is one utterance per hold, and `continuous` is not
    // supported on Chrome for Android at all.
    expect(instance.continuous).toBe(false)
    // Without interim results the caller sees nothing until they let go.
    expect(instance.interimResults).toBe(true)
  })

  it('only asks for on-device recognition when told to', () => {
    renderHook(() => useSpeechRecognition())
    expect(latest().processLocally).toBe(false)
    renderHook(() => useSpeechRecognition({ preferLocal: true }))
    expect(latest().processLocally).toBe(true)
  })

  it('goes to listening on start', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    expect(result.current.status).toBe('listening')
    expect(latest().started).toBe(1)
  })

  it('separates settled text from the part still being revised', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() =>
      latest().emit([
        { text: 'Do you have ', final: true },
        { text: 'anything tomorrow', final: false },
      ]),
    )
    expect(result.current.transcript).toBe('Do you have ')
    expect(result.current.interim).toBe('anything tomorrow')
  })

  it('rebuilds the transcript rather than appending to it', () => {
    // The real API revises interim entries in place. Appending would turn
    // "anything" then "anything tomorrow" into "anythinganything tomorrow".
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() => latest().emit([{ text: 'anything', final: false }]))
    act(() => latest().emit([{ text: 'anything tomorrow evening', final: false }]))
    expect(result.current.interim).toBe('anything tomorrow evening')
    expect(result.current.transcript).toBe('')
  })

  it('hands the final text over once, when the utterance ends', () => {
    const onResult = vi.fn()
    const { result } = renderHook(() => useSpeechRecognition({ onResult }))
    act(() => result.current.start())
    act(() => latest().emit([{ text: 'Book me in for five', final: true }]))
    expect(onResult).not.toHaveBeenCalled()
    act(() => latest().finish())
    expect(onResult).toHaveBeenCalledExactlyOnceWith('Book me in for five')
  })

  it('does not report an empty utterance', () => {
    const onResult = vi.fn()
    const { result } = renderHook(() => useSpeechRecognition({ onResult }))
    act(() => result.current.start())
    act(() => latest().emit([{ text: '   ', final: true }]))
    act(() => latest().finish())
    expect(onResult).not.toHaveBeenCalled()
  })

  it('stops rather than aborts, so the words just said survive', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() => result.current.stop())
    expect(latest().stopped).toBe(1)
    expect(latest().aborted).toBe(0)
  })

  it('explains a blocked microphone instead of showing the code', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() => latest().fail('not-allowed'))
    expect(result.current.status).toBe('error')
    expect(result.current.error).toMatch(/blocked/i)
    expect(result.current.error).not.toMatch(/not-allowed/)
  })

  it('stays quiet about an abort, which is just the caller letting go', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() => latest().fail('aborted'))
    expect(result.current.error).toBeNull()
    expect(result.current.status).toBe('listening')
  })

  it('asks the caller to repeat when nothing could be made out', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() => latest().onnomatch?.({} as SpeechRecognitionEvent))
    expect(result.current.error).toMatch(/again/i)
  })

  it('clears the previous utterance when a new one starts', () => {
    const { result } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    act(() => latest().emit([{ text: 'first', final: true }]))
    act(() => result.current.start())
    expect(result.current.transcript).toBe('')
  })

  it('releases the microphone when the component goes away', () => {
    const { result, unmount } = renderHook(() => useSpeechRecognition())
    act(() => result.current.start())
    unmount()
    expect(latest().aborted).toBe(1)
  })
})

describe('describeError', () => {
  it('has a sentence for every code the API can raise', () => {
    // The closed set from lib.dom's SpeechRecognitionErrorCode. `bad-grammar`
    // is absent on purpose: MDN says it is no longer in the specification.
    const codes: SpeechRecognitionErrorCode[] = [
      'aborted',
      'audio-capture',
      'language-not-supported',
      'network',
      'no-speech',
      'not-allowed',
      'phrases-not-supported',
      'service-not-allowed',
    ]
    for (const code of codes) {
      const message = describeError(code)
      // 'aborted' is deliberately silent.
      if (code !== 'aborted') {
        expect(message, code).not.toBe('')
        expect(message, code).not.toContain(code)
      }
    }
    expect(describeError('aborted')).toBe('')
  })
})
