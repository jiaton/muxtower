import { X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { keepFocus } from '@/components/ui/gesture'
import { clock, waitWords } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { dismissFailure } from '../live/engine'
import type { Failure } from '../live/failure'

/** Why the last thing said was not written, over the message box while Live is on, its wait counted down. Gone
 *  once something is written again, or dismissed. */
export function LiveFailure({ failure }: { failure: Failure }) {
  const now = useNow(1000)
  const { message, retryAt } = failure
  const wait = retryAt === null ? 0 : Math.ceil((retryAt - now) / 1000)
  return (
    <Banner
      tone="error"
      aligned
      action={
        <Button variant="ghost" size="icon-sm" aria-label="Dismiss" onPointerDown={keepFocus} onClick={dismissFailure}>
          <X />
        </Button>
      }
    >
      {/* Counted down for the eye only: a screen reader is told the time once, not every second. */}
      <span className="sr-only">
        {message}
        {retryAt === null ? '.' : `; try again at ${clock(new Date(retryAt))}.`}
      </span>
      <span aria-hidden className="min-w-0 flex-1">
        {message}
        {wait > 0 ? `; try again in ${waitWords(wait)}.` : '.'}
      </span>
    </Banner>
  )
}
