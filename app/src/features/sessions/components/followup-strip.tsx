import { useEffect, useState } from 'react'
import { Clock, Play, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { HeaderStrip } from '@/components/ui/header-grid'
import type { FollowupSummary } from '@/lib/api/types'
import { useCancelFollowup, useRunFollowupNow } from '../api/use-session-mutations'

function formatRemaining(nextRunAt: string, nowMs: number): string {
  const diff = Math.max(0, Math.round((Date.parse(nextRunAt) - nowMs) / 1000))
  if (Number.isNaN(diff)) return ''
  if (diff < 60) return `in ${diff}s`
  if (diff < 3600) return `in ${Math.ceil(diff / 60)}m`
  const hours = Math.floor(diff / 3600)
  const mins = Math.round((diff % 3600) / 60)
  return mins > 0 ? `in ${hours}h ${mins}m` : `in ${hours}h`
}

/** Shows pending scheduled follow-ups on a session, with Run now and Cancel actions. */
export function FollowupStrip({ daemonId, followups }: { daemonId: string; followups: FollowupSummary[] }) {
  const [nowMs, setNowMs] = useState(() => Date.now())
  const cancel = useCancelFollowup(daemonId)
  const runNow = useRunFollowupNow(daemonId)

  useEffect(() => {
    if (!followups.length) return
    const id = window.setInterval(() => setNowMs(Date.now()), 15_000)
    return () => window.clearInterval(id)
  }, [followups.length])

  if (!followups.length) return null
  const busy = cancel.isPending || runNow.isPending

  return (
    <>
      {followups.map((item) => {
        const remaining = formatRemaining(item.next_run_at, nowMs)
        const runs = item.repeat || (item.max_runs ?? 1) > 1 ? ` (${(item.runs_done ?? 0) + 1}/${item.max_runs ?? 1})` : ''
        return (
          <HeaderStrip
            key={item.id}
            icon={<Clock />}
            title={item.instruction}
            action={
              <span className="inline-flex items-center gap-1.5">
                <Button
                  variant="plain"
                  size="xs"
                  disabled={busy}
                  title="Run this follow-up now"
                  onClick={() => runNow.mutate(item.id)}
                  className="inline-flex items-center gap-1 text-xs text-accent hover:underline"
                >
                  <Play className="size-3" aria-hidden /> Run now
                </Button>
                <Button
                  variant="plain"
                  size="xs"
                  disabled={busy}
                  title="Cancel this follow-up"
                  onClick={() => cancel.mutate(item.id)}
                  className="inline-flex items-center gap-0.5 text-xs text-fg-muted hover:text-fg"
                >
                  <X className="size-3" aria-hidden /> Cancel
                </Button>
              </span>
            }
          >
            <span className="font-medium text-fg">
              Follow-up {remaining}
              {runs}
            </span>
            <span className="mx-1.5 text-fg-faint">·</span>
            <span>{item.instruction}</span>
          </HeaderStrip>
        )
      })}
    </>
  )
}
