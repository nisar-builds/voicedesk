/**
 * The half of the Web Speech API that TypeScript does not ship.
 *
 * `lib.dom.d.ts` already declares `SpeechRecognitionEvent`,
 * `SpeechRecognitionErrorEvent`, `SpeechRecognitionResult`,
 * `SpeechRecognitionResultList`, `SpeechRecognitionAlternative`, the
 * `SpeechRecognitionErrorCode` union and all of `SpeechSynthesis` — so none of
 * those are redeclared here. What it does not declare is the
 * `SpeechRecognition` interface itself or its two global constructors, which
 * is what this file adds.
 *
 * Written against the MDN reference, not from memory. Two things worth
 * knowing, because they shape the code that uses this:
 *
 *   - `grammars` is gone. MDN: "The concept of grammar has been removed from
 *     the Web Speech API." It is not declared here, so using it will not
 *     compile.
 *   - Recognition is usually NOT on-device. MDN: "On some browsers, speech
 *     recognition uses a server-based recognition engine by default. Your
 *     audio is sent to a web service for recognition processing, so
 *     recognition won't work offline unless you require on-device recognition
 *     using processLocally." That is why `processLocally` is here and why the
 *     README is careful to say audio never reaches *the VoiceDesk server*
 *     rather than that it never leaves the machine.
 */

/** Contextual biasing — a word list the recogniser should favour. */
interface SpeechRecognitionPhrase {
  readonly phrase: string
  readonly boost: number
}

/** How good the on-device model needs to be, for `available` and `install`. */
type SpeechRecognitionQuality = 'command' | 'dictation' | 'conversation'

/** What `SpeechRecognition.available()` resolves to. */
type SpeechRecognitionAvailability =
  | 'available'
  | 'downloading'
  | 'downloadable'
  | 'unavailable'

interface SpeechRecognitionPackOptions {
  langs: string[]
  quality?: SpeechRecognitionQuality
  /** `install` requires this to be true. */
  processLocally?: boolean
}

interface SpeechRecognition extends EventTarget {
  /** BCP-47. Defaults to the document's `lang`, else the user agent's. */
  lang: string
  /** Keep listening after the first result. Default false. */
  continuous: boolean
  /** Emit partial results as the caller is still speaking. */
  interimResults: boolean
  /** Alternatives per result. Default 1. */
  maxAlternatives: number
  /** Require on-device processing. Default false. */
  processLocally: boolean
  /** Words to bias towards. */
  phrases: SpeechRecognitionPhrase[]
  /** Let the engine infer punctuation. */
  unspokenPunctuation: boolean

  start(): void
  /** Stop, and try to return a result from the audio captured so far. */
  stop(): void
  /** Stop, and return nothing. */
  abort(): void

  onaudiostart: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onaudioend: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onstart: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onend: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onsoundstart: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onsoundend: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onspeechstart: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onspeechend: ((this: SpeechRecognition, ev: Event) => unknown) | null
  onresult:
    | ((this: SpeechRecognition, ev: SpeechRecognitionEvent) => unknown)
    | null
  onnomatch:
    | ((this: SpeechRecognition, ev: SpeechRecognitionEvent) => unknown)
    | null
  onerror:
    | ((this: SpeechRecognition, ev: SpeechRecognitionErrorEvent) => unknown)
    | null

  addEventListener<K extends keyof SpeechRecognitionEventMap>(
    type: K,
    listener: (this: SpeechRecognition, ev: SpeechRecognitionEventMap[K]) => unknown,
    options?: boolean | AddEventListenerOptions,
  ): void
  removeEventListener<K extends keyof SpeechRecognitionEventMap>(
    type: K,
    listener: (this: SpeechRecognition, ev: SpeechRecognitionEventMap[K]) => unknown,
    options?: boolean | EventListenerOptions,
  ): void
}

interface SpeechRecognitionEventMap {
  audiostart: Event
  audioend: Event
  start: Event
  end: Event
  soundstart: Event
  soundend: Event
  speechstart: Event
  speechend: Event
  result: SpeechRecognitionEvent
  nomatch: SpeechRecognitionEvent
  error: SpeechRecognitionErrorEvent
}

interface SpeechRecognitionConstructor {
  prototype: SpeechRecognition
  new (): SpeechRecognition
  /** Whether a language can be recognised, and whether a pack must be fetched. */
  available?(
    options: SpeechRecognitionPackOptions,
  ): Promise<SpeechRecognitionAvailability>
  /** Download an on-device language pack. Needs a user gesture. */
  install?(options: SpeechRecognitionPackOptions): Promise<boolean>
}

/**
 * No `export {}` and no `declare global` in this file, deliberately: an
 * ambient declaration file with a top-level export becomes a module, and its
 * interfaces stop being global. Everything here is meant to be global, so the
 * file stays a script and `interface Window` merges with the built-in one.
 */
interface Window {
  SpeechRecognition?: SpeechRecognitionConstructor
  /** Safari and older Chrome. Still the only spelling on Safari. */
  webkitSpeechRecognition?: SpeechRecognitionConstructor
}
