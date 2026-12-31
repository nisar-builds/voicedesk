/**
 * What to say when the browser cannot do this.
 *
 * Named browsers rather than "your browser is not supported", because the
 * caller can act on the first and not the second. The versions come from MDN's
 * compatibility data, checked while this was written.
 */

export interface SupportNoticeProps {
  supported: boolean
}

export function SupportNotice({ supported }: SupportNoticeProps) {
  if (supported) return null
  return (
    <div
      role="alert"
      className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-4 text-sm text-amber-200"
    >
      <p className="font-medium">This browser cannot recognise speech.</p>
      <p className="mt-1 text-amber-200/80">
        Speech recognition needs Chrome 139+, Edge, Safari 14.1+ or Firefox 160+.
        Everything else on this page still works — you can type instead.
      </p>
    </div>
  )
}
