import { AlarmClock, Play, Webhook } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, listItem } from '@/components/ui/intents'
import { MetaLine } from '@/components/ui/meta-line'
import { cn } from '@/lib/cn'
import { useTriggerActions } from '../hooks/use-trigger-actions'
import { isEnded, type TriggerEntry } from '../model/order'
import { hasTwoClocks, lastSaid, nextSaid, scheduleText } from '../model/timing'
import { whereText } from '../model/where'
import { ResultMark } from './result-mark'
import { TriggerMenu } from './trigger-menu'

export interface TriggerLineProps {
  entry: TriggerEntry
  now: number
  nameOf: (daemonId: string, sessionId: string) => string | undefined
  /** its hub, named where there are several */
  hub?: string
  onOpen: () => void
  onEdit?: () => void
}

/** A trigger in a list, two lines: its name and its next time (or why there is none); when, where and how it went
 *  last. A schedule by another clock than this device's says both times, on a line of its own. The line opens it; its
 *  "⋯" holds what can be done with it, an ended one has Start again in its place. */
export function TriggerLine({ entry, now, nameOf, hub, onOpen, onEdit }: TriggerLineProps) {
  const { trigger: t, daemon } = entry
  const { actions, busy, error } = useTriggerActions(entry, onEdit)
  const ended = isEnded(t)
  const again = ended ? actions.find((a) => a.id === 'again') : undefined
  const next = nextSaid(t, now)
  const last = lastSaid(t, now)
  const twoClocks = !!t.plan && hasTwoClocks(t.plan, now)
  const Source = t.plan ? AlarmClock : Webhook
  return (
    <li className={listItem({})} data-trigger={t.name}>
      <div className="flex items-center gap-1 pr-2 pl-4 sm:pr-3 sm:pl-6">
        <Button variant="plain" onClick={onOpen} className="flex min-w-0 flex-1 items-start gap-2 py-2 text-left">
          <span className={cn(ink.quiet, 'flex h-6 items-center')}>
            <Source aria-hidden className="size-4" />
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="flex min-w-0 items-baseline justify-between gap-3">
              <span className={cn(ink.strong, 'truncate')}>{t.name}</span>
              <span className={cn(next.asks ? ink.asking : ended ? ink.hint : ink.body, ink.count, 'shrink-0')}>{next.words}</span>
            </span>
            {twoClocks ? <span className={ink.meta}>{scheduleText(t, now)}</span> : null}
            <span className="flex min-w-0 items-center justify-between gap-3">
              <MetaLine>
                {twoClocks ? null : <span className="shrink-0">{scheduleText(t, now)}</span>}
                <span className="truncate">{whereText(t, (id) => nameOf(daemon.id, id))}</span>
                {t.origin?.kind === 'agent' ? <span className="truncate">by the agent</span> : null}
                {hub ? <span className="truncate">{hub}</span> : null}
              </MetaLine>
              {last ? (
                <span className={cn(ink.meta, ink.count, 'flex shrink-0 items-center gap-1')}>
                  {last.result ? <ResultMark result={last.result} className="size-3" /> : null}
                  {last.words}
                </span>
              ) : null}
            </span>
          </span>
        </Button>
        {again ? (
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={`Start ${t.name} again`}
            title="Start again"
            disabled={busy}
            onClick={again.act}
          >
            <Play />
          </Button>
        ) : (
          <TriggerMenu entry={entry} actions={actions} />
        )}
      </div>
      {error ? (
        <Banner tone="error" className="mx-4 mb-2">
          {error.message}
        </Banner>
      ) : null}
    </li>
  )
}
