import { Clock } from 'lucide-react'
import { ink, look } from '@/components/ui/intents'
import type { Session } from '@/lib/api/types'
import { continuesOf, isRunning, quietLine } from '@/lib/continues'
import { cn } from '@/lib/cn'
import { useNow } from '@/lib/use-now'
import { LimitTaps } from './limit-taps'

/** Stopped at a usage limit it goes on from without the owner: one quiet line over the message box, as nobody is needed, with
 *  what can be tapped all the same. */
export function LimitStrip({ daemonId, session }: { daemonId: string; session: Session }) {
  const now = useNow()
  const continues = continuesOf(session)
  const line = continues && quietLine(continues, now)
  if (!line) return null
  return (
    <div className={`${look.rule.top} flex min-h-10 flex-wrap items-center gap-x-2 px-3 py-1 sm:px-4`}>
      <span role="status" className={cn(ink.hint, 'flex min-w-0 flex-1 items-center gap-2', isRunning(continues) && 'basis-full')}>
        <Clock aria-hidden className="size-4 shrink-0" />
        {line}
      </span>
      <LimitTaps daemonId={daemonId} sessionId={session.id} continues={continues} quiet />
    </div>
  )
}
