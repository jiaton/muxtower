import { Clock } from 'lucide-react'
import { ink, look } from '@/components/ui/intents'
import type { Session } from '@/lib/api/types'
import { continuesOf, waitsText } from '@/lib/continues'
import { useNow } from '@/lib/use-now'

/** Stopped at a usage limit it goes on from by itself: one quiet line over the message box, as nobody is needed. */
export function LimitStrip({ session }: { session: Session }) {
  const now = useNow()
  const continues = continuesOf(session)
  if (continues?.state !== 'waits') return null
  return (
    <div role="status" className={`${look.rule.top} flex min-h-10 items-center gap-2 px-3 py-1 sm:px-4`}>
      <Clock aria-hidden className="size-4 shrink-0" />
      <span className={`${ink.hint} min-w-0 flex-1`}>{waitsText(continues, now)}</span>
    </div>
  )
}
