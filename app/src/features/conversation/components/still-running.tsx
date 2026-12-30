import { SquareTerminal } from 'lucide-react'
import { ink, look } from '@/components/ui/intents'

/** What the agent still runs in the background (`Session.background_tasks`: "1 shell"), as one quiet line under the
 *  conversation; the terminal draws it itself. Only told: the session's state says nothing of it, so the icon is still.
 *  None is said as nothing, never as "none running": an older daemon tells none, nor does a bar cut by a narrow pane. */
export function StillRunning({ tasks }: { tasks?: string[] }) {
  if (!tasks?.length) return null
  return (
    <p className={`${look.surface} ${ink.meta} flex shrink-0 items-center gap-1.5 px-3 pt-1 pb-1.5`}>
      <SquareTerminal aria-hidden className="size-3.5 shrink-0" />
      <span className="truncate">Still running: {tasks.join(', ')}</span>
    </p>
  )
}
