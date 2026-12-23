import { X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { keepFocus } from '@/components/ui/gesture'
import { clock, waitWords } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { sameTarget } from '../live/clip'
import { dismissFailure, retryFailed } from '../live/engine'
import type { Failure } from '../live/failure'
import type { Target } from '../live/pipeline'

/** What became of the speech itself: how much is kept, and whose, or that it was let go. */
function keptWords({ kept, missed, expired }: Failure, here: Target): string {
  if (!kept) return expired ? ' What you said was kept for 5 minutes, and is gone now.' : ''
  const where = sameTarget(kept.target, here) ? '' : ' for another session'
  const more = missed ? '; more did not fit' : ''
  const older = expired ? ' What was older than 5 minutes is gone.' : ''
  return ` ${Math.max(1, Math.round(kept.ms / 1000))} s of speech kept${where}${more}.${older}`
}

/** Why the last thing said was not written, over the message box while Live is on, its wait counted down. With
 *  the speech kept (`live/clip.ts`): Retry, once the wait is over, and Drop. Without: gone once something is
 *  written again, or dismissed. */
export function LiveFailure({ failure, daemonId, sessionId }: { failure: Failure } & Target) {
  const now = useNow(1000)
  const { message, retryAt, kept, retrying } = failure
  const wait = retryAt === null ? 0 : Math.ceil((retryAt - now) / 1000)
  const speech = keptWords(failure, { daemonId, sessionId })
  return (
    <Banner
      tone="error"
      aligned
      action={
        kept ? null : (
          <Button variant="ghost" size="icon-sm" aria-label="Dismiss" onPointerDown={keepFocus} onClick={dismissFailure}>
            <X />
          </Button>
        )
      }
    >
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
        {/* Counted down for the eye only: a screen reader is told the time once, not every second. */}
        <span className="sr-only">
          {message}
          {retryAt === null ? '.' : `; try again at ${clock(new Date(retryAt))}.`}
          {speech}
        </span>
        <span aria-hidden className="min-w-0 flex-1 basis-48">
          {message}
          {wait > 0 ? `; try again in ${waitWords(wait)}.` : '.'}
          {speech}
        </span>
        {kept ? (
          <span className="flex gap-2">
            <Button variant="secondary" size="xs" disabled={retrying || wait > 0} onPointerDown={keepFocus} onClick={retryFailed}>
              {retrying ? 'Retrying…' : 'Retry'}
            </Button>
            <Button variant="ghost" size="xs" onPointerDown={keepFocus} onClick={dismissFailure}>
              Drop
            </Button>
          </span>
        ) : null}
      </div>
    </Banner>
  )
}
