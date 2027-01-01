import { AlarmClock, History } from 'lucide-react'
import { useMemo, useState } from 'react'
import { EmptyState } from '@/components/ui/empty-state'
import { look } from '@/components/ui/intents'
import { RowToggle } from '@/components/ui/row-toggle'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { entryKey } from '@/features/sessions/model/facets'
import { useNow } from '@/lib/use-now'
import { ordered, type TriggerEntry } from '../model/order'
import type { Example } from '../model/examples'
import { AskAgent } from './ask-agent'
import { ExampleList } from './examples'
import { TriggerDialog } from './trigger-dialog'
import { TriggerEditor } from './trigger-editor'
import { TriggerLine } from './trigger-line'
import { TriggerOpened } from './trigger-opened'

/** What of a list is open: a trigger, or its form. Kept by whoever draws the list, above its sheet or pane, so that it
 *  stays open when the page is folded or unfolded. */
export interface OpenTrigger {
  key: string
  /** its form is open, on the trigger as it was then: what is typed outlives a list read again without it */
  editing: TriggerEntry | null
}

/** Triggers as a list, in the page's order, the ended folded under it. */
export function TriggerList({
  entries,
  hubs,
  examples,
  onExample,
  onOpen,
}: {
  entries: readonly TriggerEntry[]
  /** how many hubs there are: each line names its own where there are several */
  hubs: number
  /** ready-made ones to begin with, while there is none */
  examples: readonly Example[]
  onExample: (example: Example) => void
  onOpen: (open: OpenTrigger) => void
}) {
  const now = useNow()
  const [showEnded, setShowEnded] = useState(false)
  const sessions = useSessionEntries().entries
  const byKey = useMemo(() => new Map(sessions.map((e) => [e.key, e.session])), [sessions])
  const { open, ended } = useMemo(() => ordered(entries), [entries])
  const line = (entry: TriggerEntry) => (
    <TriggerLine
      key={entry.key}
      entry={entry}
      now={now}
      sessionOf={(id) => byKey.get(entryKey(entry.daemon.id, id))}
      hub={hubs > 1 ? entry.daemon.name : undefined}
      onOpen={() => onOpen({ key: entry.key, editing: null })}
      onEdit={() => onOpen({ key: entry.key, editing: entry })}
    />
  )
  if (!entries.length)
    return (
      <div className="flex flex-col gap-4 p-4">
        <EmptyState icon={<AlarmClock />} title="No triggers yet">
          <AskAgent />
        </EmptyState>
        <ExampleList examples={examples} onPick={onExample} />
      </div>
    )
  return (
    <>
      <ul aria-label="Triggers" className="flex flex-col">
        {open.map(line)}
      </ul>
      {ended.length ? (
        <>
          <div className="px-4 pt-4 pb-1 sm:px-6">
            <RowToggle
              icon={<History aria-hidden />}
              label={`Ended · ${ended.length}`}
              open={showEnded}
              onToggle={() => setShowEnded(!showEnded)}
            />
          </div>
          {showEnded ? (
            <ul aria-label="Ended" className={`${look.rule.top} flex flex-col`}>
              {ended.map(line)}
            </ul>
          ) : null}
        </>
      ) : null}
    </>
  )
}

/** The trigger a list has open, over it: its history and what can be done with it, or its form. A hub from before timers
 *  has today's dialog for it. Gone (deleted elsewhere), nothing is open. */
export function OpenedTrigger({
  entries,
  open,
  onChange,
  onShowSetting,
}: {
  entries: readonly TriggerEntry[]
  open: OpenTrigger | null
  onChange: (open: OpenTrigger | null) => void
  onShowSetting?: (daemonId: string) => void
}) {
  const close = () => onChange(null)
  if (open?.editing?.timers)
    return <TriggerEditor hubs={[open.editing.daemon]} trigger={open.editing.trigger} onClose={close} onShowSetting={onShowSetting} />
  const entry = open && entries.find((e) => e.key === open.key)
  if (!entry) return null
  if (!entry.timers)
    return (
      <TriggerDialog
        daemonId={entry.daemon.id}
        trigger={entry.trigger}
        onClose={close}
        onShowSetting={onShowSetting && (() => onShowSetting(entry.daemon.id))}
      />
    )
  return <TriggerOpened entry={entry} onClose={close} onEdit={() => onChange({ ...open, editing: entry })} />
}
