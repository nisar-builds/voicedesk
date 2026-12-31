/**
 * How loud the microphone is right now, for the level meter.
 *
 * Separate from recognition on purpose: the Web Speech API tells you nothing
 * about volume, so without this the caller holds the button with no sign that
 * anything is being heard. That silence is the single most confusing moment in
 * a voice interface — the difference between "it is listening" and "it is
 * broken" is this bar moving.
 *
 * The analyser runs on its own `getUserMedia` stream. That means the browser
 * asks for the microphone once for this and, separately, for recognition —
 * but the permission is per origin, so the caller is only ever prompted once.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

export type MicPermission = 'unknown' | 'granted' | 'denied' | 'unavailable'

export interface MicLevelState {
  /** 0 to 1, smoothed. Zero when not listening. */
  level: number
  permission: MicPermission
  error: string | null
  start: () => Promise<void>
  stop: () => void
}

/** How much of the previous value to keep. Stops the bar flickering. */
const SMOOTHING = 0.6

export function useMicLevel(): MicLevelState {
  const [level, setLevel] = useState(0)
  const [permission, setPermission] = useState<MicPermission>('unknown')
  const [error, setError] = useState<string | null>(null)

  const stream = useRef<MediaStream | null>(null)
  const context = useRef<AudioContext | null>(null)
  const frame = useRef<number | null>(null)
  const smoothed = useRef(0)

  const stop = useCallback(() => {
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current)
      frame.current = null
    }
    stream.current?.getTracks().forEach((track) => track.stop())
    stream.current = null
    void context.current?.close()
    context.current = null
    smoothed.current = 0
    setLevel(0)
  }, [])

  const start = useCallback(async () => {
    if (stream.current) return
    if (!navigator.mediaDevices?.getUserMedia) {
      setPermission('unavailable')
      setError('This browser cannot reach the microphone.')
      return
    }

    try {
      const media = await navigator.mediaDevices.getUserMedia({ audio: true })
      stream.current = media
      setPermission('granted')
      setError(null)

      const audio = new AudioContext()
      context.current = audio
      const source = audio.createMediaStreamSource(media)
      const analyser = audio.createAnalyser()
      // Small window: we want responsiveness, not frequency precision.
      analyser.fftSize = 512
      source.connect(analyser)

      const samples = new Uint8Array(analyser.frequencyBinCount)
      const tick = () => {
        analyser.getByteTimeDomainData(samples)
        // Root mean square around the 128 midpoint, which is silence for
        // 8-bit time-domain data.
        let sum = 0
        for (const sample of samples) {
          const centred = (sample - 128) / 128
          sum += centred * centred
        }
        const rms = Math.sqrt(sum / samples.length)
        // Speech sits low in this range, so scale up and clamp rather than
        // show a bar that barely moves.
        const scaled = Math.min(1, rms * 3)
        smoothed.current = smoothed.current * SMOOTHING + scaled * (1 - SMOOTHING)
        setLevel(smoothed.current)
        frame.current = requestAnimationFrame(tick)
      }
      frame.current = requestAnimationFrame(tick)
    } catch (cause) {
      const name = cause instanceof DOMException ? cause.name : ''
      if (name === 'NotAllowedError' || name === 'SecurityError') {
        setPermission('denied')
        setError('The microphone is blocked. Allow it in your browser, then reload.')
      } else if (name === 'NotFoundError' || name === 'OverconstrainedError') {
        setPermission('unavailable')
        setError('No microphone was found.')
      } else {
        setPermission('unavailable')
        setError('The microphone could not be opened.')
      }
    }
  }, [])

  // Release the device when the page goes away. A microphone left open shows
  // a recording indicator in the tab, which is alarming and rightly so.
  useEffect(() => stop, [stop])

  return { level, permission, error, start, stop }
}
