import { Play } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, listItem } from '@/components/ui/intents'
import { MetaLine } from '@/components/ui/meta-line'
import { isAssistant } from '@/features/sessions/model/facets'
import type { Session } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { useTriggerActions } from '../hooks/use-trigger-actions'
import { paceText, slowedSaid } from '../model/events'
import { makerText } from '../model/maker'
import { isEnded, type TriggerEntry } from '../model/order'
import { hasTwoClocks, lastSaid, nextSaid, scheduleText, signOf } from '../model/timing'
import { FRESH_FIRST, whereText } from '../model/where'
import { FreshNow } from './fresh-now'
import { ResultMark } from './result-mark'
import { TriggerMenu } from './trigger-menu'
import { TriggerSign } from './trigger-sign'

export interface TriggerLineProps {
  entry: TriggerEntry
  now: number
  /** a session of its hub's */
  sessionOf: (sessionId: string) => Session | undefined
  /** its hub, named where there are several */
  hub?: string
  onOpen: () => void
  onEdit?: () => void
}

/** Where it goes. "writer, fresh start first" is "writer, fresh" where the line has no room for all of it: its last words
 *  wrap onto a second line, which is not shown. */
function Where({ words }: { words: string }) {
  if (!words.endsWith(FRESH_FIRST)) return <span className="truncate">{words}</span>
  return (
    <span className="h-lh min-w-0 overflow-hidden whitespace-normal">
      <span className="inline-block max-w-full truncate align-top">{words.slice(0, -REST.length)}</span>{' '}
      <span className="inline-block align-top whitespace-nowrap">{REST.trim()}</span>
    </span>
  )
}
const REST = ' start first'

/** A trigger in a list, two lines: its name and its next time (or why there is none); when, where and how it went
 *  last. A schedule by another clock than this device's says both times, on a line of its own. The line opens it; its
 *  "⋯" holds what can be done with it, an ended one has Start again in its place. */
export function TriggerLine({ entry, now, sessionOf, hub, onOpen, onEdit }: TriggerLineProps) {
  const { trigger: t } = entry
  const { actions, busy, error, question } = useTriggerActions(entry, onEdit)
  const ended = isEnded(t)
  const again = ended ? actions.find((a) => a.id === 'again') : undefined
  const goesTo = t.session_id ? sessionOf(t.session_id) : undefined
  const next = nextSaid(t, now, goesTo)
  const last = lastSaid(t, now)
  const slowed = t.enabled && !ended && t.slowed ? slowedSaid(t.slowed, now) : null
  const pace = t.enabled && !ended && !slowed ? paceText(t.runs_24h) : ''
  // The Concierge's own, for itself: where it goes says it already.
  const maker = goesTo && isAssistant(goesTo) && t.origin?.session_id === goesTo.id ? null : makerText(t, sessionOf)
  const twoClocks = !!t.plan && hasTwoClocks(t.plan, now)
  return (
    <li className={listItem({})} data-trigger={t.name}>
      <div className="flex items-center gap-1 pr-2 pl-4 sm:pr-3 sm:pl-6">
        <Button variant="plain" onClick={onOpen} className="flex min-w-0 flex-1 items-start gap-2 py-2 text-left">
          <span className={cn(ink.quiet, 'flex h-6 items-center')}>
            <TriggerSign kind={signOf(t)} className="size-4" />
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="flex min-w-0 items-baseline justify-between gap-3">
              <span className={cn(ink.strong, 'truncate')}>{t.name}</span>
              <span className={cn(next.asks ? ink.asking : ended ? ink.hint : ink.body, ink.count, 'shrink-0')}>
                {next.short ?? next.words}
              </span>
              {!next.words && pace ? <span className={cn(ink.meta, ink.count, 'shrink-0')}>{pace}</span> : null}
            </span>
            {slowed ? <span className={ink.meta}>{[slowed.why, slowed.next].filter(Boolean).join(' · ')}</span> : null}
            {twoClocks ? <span className={ink.meta}>{scheduleText(t, now)}</span> : null}
            <span className="flex min-w-0 items-center justify-between gap-3">
              <MetaLine>
                {twoClocks ? null : <span className="shrink-0">{scheduleText(t, now)}</span>}
                <Where words={whereText(t, (id) => sessionOf(id)?.name)} />
                {maker ? <span className="truncate">{maker}</span> : null}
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
      {question ? <FreshNow trigger={t.name} daemonId={entry.daemon.id} {...question} /> : null}
      {error ? (
        <Banner tone="error" className="mx-4 mb-2">
          {error.message}
        </Banner>
      ) : null}
    </li>
  )
}
