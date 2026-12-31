/**
 * The honest version of the privacy claim.
 *
 * It would be easy to write "your voice never leaves your device". It is not
 * true. MDN: "Your audio is sent to a web service for recognition processing"
 * unless the page asks for on-device recognition. What IS true is that no
 * audio reaches the VoiceDesk server, which is a real property worth stating
 * exactly.
 */

export interface PrivacyNoteProps {
  /** Whether on-device recognition was requested. */
  local: boolean
}

export function PrivacyNote({ local }: PrivacyNoteProps) {
  return (
    <p className="text-xs leading-relaxed text-slate-500">
      Your speech is recognised by the browser and only the text is sent to
      VoiceDesk — no audio reaches this server.{' '}
      {local
        ? 'On-device recognition was requested, so your browser may process it locally.'
        : 'Your browser may still send the audio to its own recognition service.'}
    </p>
  )
}
