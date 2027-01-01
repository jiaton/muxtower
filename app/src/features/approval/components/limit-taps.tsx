import { Children, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import type { Continues } from '@/lib/api/types'
import { tapLabel, tapsOf } from '@/lib/continues'
import { useControlSize } from '@/lib/use-control-size'
import { useNow } from '@/lib/use-now'
import { useResumeLimit } from '../api/use-resume-limit'

/** What can be tapped for a session at a usage limit, as the hub offers it, and `children` after what resumes it. Off until
 *  the hub has answered. What takes it back has a border only where it stands alone under the card's words; `quiet`: in a line
 *  beside its words, never. */
export function LimitTaps({
  daemonId,
  sessionId,
  continues,
  quiet = false,
  children,
}: {
  daemonId: string
  sessionId: string
  continues: Continues | null
  quiet?: boolean
  children?: ReactNode
}) {
  const now = useNow()
  const size = useControlSize()
  const resume = useResumeLimit(daemonId, sessionId)
  const taps = continues ? tapsOf(continues) : []
  const alone = !quiet && !Children.toArray(children).length && taps.length === 1
  const button = (tap: (typeof taps)[number]) => (
    <Button
      key={tap}
      variant={tap === 'cancel' && !alone ? 'ghost' : 'outline'}
      size={size}
      disabled={resume.isPending}
      onClick={() => resume.mutate({ tap, failedSince: continues!.failed_since! })}
    >
      {tapLabel(tap, continues!, now)}
    </Button>
  )
  if (!taps.length && !children && !resume.error) return null
  return (
    <>
      <div className={quiet ? 'flex shrink-0 gap-1' : 'flex flex-wrap gap-2 empty:hidden'}>
        {taps.filter((t) => t !== 'cancel').map(button)}
        {children}
        {taps.filter((t) => t === 'cancel').map(button)}
      </div>
      {resume.error ? (
        <Banner tone="error" className={quiet ? 'w-full' : undefined}>
          {resume.error.message}
        </Banner>
      ) : null}
    </>
  )
}
