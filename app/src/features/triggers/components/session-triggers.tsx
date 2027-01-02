import { History, Plus, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { ink, look } from '@/components/ui/intents'
import { MetaLine } from '@/components/ui/meta-line'
import { Popover } from '@/components/ui/popover'
import { RowToggle } from '@/components/ui/row-toggle'
import { cn } from '@/lib/cn'
import { useDaemon } from '@/lib/daemons/store'
import { PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useNow } from '@/lib/use-now'
import { HeaderClock } from '@/features/sessions/components/header-clock'
import { useDaemonSessions, useSession } from '@/features/sessions/api/use-sessions'
import { useHasTimers, useSessionTriggers, useTriggerEntries } from '../api/session-index'
import { useTriggerActions } from '../hooks/use-trigger-actions'
import { makerText } from '../model/maker'
import { doesText, slowedLine } from '../model/events'
import { countOf, hasClock, ordered, setOffBy, type TriggerEntry } from '../model/order'
import { clockSaid, hasTwoClocks, nextSaid, pausedShort, planText, type ClockSaid } from '../model/timing'
import { doesThere } from '../model/where'
import { AskAgent } from './ask-agent'
import { DeleteTrigger } from './delete-trigger'
import { FreshNow } from './fresh-now'
import { TriggerEditor } from './trigger-editor'
import { OpenedTrigger, type OpenTrigger } from './trigger-list'
import { TriggerSign } from './trigger-sign'

/** One of a session's triggers: what it does next, when it goes off, and its actions as buttons. Its name opens it. */
function Block({ entry, now, onOpen }: { entry: TriggerEntry; now: number; onOpen: () => void }) {
  const { trigger: t } = entry
  const { actions, busy, error, question } = useTriggerActions(entry)
  const [deleting, setDeleting] = useState(false)
  const { session } = useSession(entry.daemon.id, t.session_id ?? '')
  const next = nextSaid(t, now, session)
  const twoClocks = !!t.plan && hasTwoClocks(t.plan, now) // longer: on as many lines as it needs
  const asks = t.approval.state === 'pending'
  const { session: made } = useSession(entry.daemon.id, t.origin?.session_id ?? '')
  const maker = makerText(t, () => made)
  const slowed = slowedLine(t, now)
  return (
    <li className="flex flex-col gap-2 py-3" data-trigger={t.name}>
      <Button variant="plain" onClick={onOpen} className="flex min-w-0 flex-col gap-0.5 text-left">
        <span className="flex w-full min-w-0 items-baseline justify-between gap-3">
          <span className={cn(ink.strong, 'truncate')}>{t.name}</span>
          <span className={cn(next.asks ? ink.asking : ink.body, ink.count, 'shrink-0')}>{pausedShort(t) ?? next.short ?? next.words}</span>
        </span>
        {slowed ? <span className={ink.meta}>{slowed}</span> : null}
        <MetaLine className={cn(twoClocks && 'whitespace-normal')}>
          <span className={cn(!twoClocks && 'truncate')}>{planText(t, now)}</span>
          {maker ? <span className="shrink-0">{maker}</span> : null}
        </MetaLine>
      </Button>
      <div className="flex flex-wrap gap-2">
        {asks ? (
          <Button variant="outline" size="sm" onClick={onOpen}>
            Review
          </Button>
        ) : (
          actions.map((a) => (
            <Button key={a.id} variant="outline" size="sm" disabled={busy} onClick={a.act}>
              <a.icon /> {a.label}
            </Button>
          ))
        )}
        <Button variant="ghost" size="sm" className="ml-auto" aria-label={`Delete ${t.name}`} onClick={() => setDeleting(true)}>
          <Trash2 /> Delete
        </Button>
      </div>
      {question ? <FreshNow trigger={t.name} daemonId={entry.daemon.id} {...question} /> : null}
      {error ? <Banner tone="error">{error.message}</Banner> : null}
      {deleting ? <DeleteTrigger entry={entry} onClose={() => setDeleting(false)} /> : null}
    </li>
  )
}

/** That its agent can set one up itself: for that it needs muxtower's tools, which a session muxtower started has (as
 *  far as the app can tell); but one that only signs its CLI in has no agent. */
function AskItsAgent({ daemonId, sessionId }: { daemonId: string; sessionId: string }) {
  const { session } = useSession(daemonId, sessionId)
  const timers = useHasTimers(daemonId)
  return timers && session?.source === 'launched' && !session.archived_at && !session.login_terminal ? <AskAgent /> : null
}

/** The triggers this session sets off elsewhere, under what it does for that: each with what it does there. A tap opens one;
 *  the rest is done where it goes, or on the page. */
function Elsewhere({
  daemonId,
  name,
  groups,
  onOpen,
}: {
  daemonId: string
  /** the session's */
  name: string
  groups: ReturnType<typeof setOffBy>
  onOpen: (open: OpenTrigger) => void
}) {
  const sessions = useDaemonSessions(daemonId).data
  return groups.map(({ on, entries: own }) => {
    const title = `When ${doesText(name, on)}`
    return (
      <section key={title} aria-label={title} className="flex flex-col pt-3">
        <h3 className={cn(ink.eyebrow, 'break-words')}>{title}</h3>
        <ul className={cn(look.rows, 'flex flex-col')}>
          {own.map(({ key, trigger: t }) => (
            <li key={key}>
              <Button
                variant="plain"
                onClick={() => onOpen({ key, editing: null })}
                className="flex w-full min-w-0 items-baseline justify-between gap-3 py-2 text-left"
              >
                <span className={cn(ink.body, 'max-w-3/5 shrink-0 truncate')}>{t.name}</span>
                <span className={cn(ink.meta, 'truncate')}>{doesThere(t, (id) => sessions?.find((s) => s.id === id)?.name)}</span>
              </Button>
            </li>
          ))}
        </ul>
      </section>
    )
  })
}

/** `empty`: what stands there while none is aimed at it. */
function Blocks({ entries, empty, onOpen }: { entries: readonly TriggerEntry[]; empty: ReactNode; onOpen: (open: OpenTrigger) => void }) {
  const now = useNow()
  const [showEnded, setShowEnded] = useState(false)
  const { open, ended } = ordered(entries)
  const block = (entry: TriggerEntry) => (
    <Block key={entry.key} entry={entry} now={now} onOpen={() => onOpen({ key: entry.key, editing: null })} />
  )
  if (!entries.length) return <div className="flex flex-col gap-1">{empty}</div>
  return (
    <div>
      {open.length ? (
        <ul aria-label="Triggers" className={cn(look.rows, 'flex flex-col')}>
          {open.map(block)}
        </ul>
      ) : null}
      {ended.length ? (
        <>
          <RowToggle
            icon={<History aria-hidden />}
            label={`Ended · ${ended.length}`}
            open={showEnded}
            onToggle={() => setShowEnded(!showEnded)}
          />
          {showEnded ? (
            <ul aria-label="Ended" className={cn(look.rows, 'flex flex-col')}>
              {ended.map(block)}
            </ul>
          ) : null}
        </>
      ) : null}
    </div>
  )
}

/** A session's triggers, the one sheet of them: every one aimed at it, those it sets off elsewhere, and New with the session chosen. Its parts, for
 *  the two ways in: `over` is drawn outside what holds the list, so that it stays when a popover closes under it. */
function useSheet(daemonId: string, sessionId: string) {
  const daemon = useDaemon(daemonId)
  const entries = useSessionTriggers(daemonId, sessionId)
  const all = useTriggerEntries()
  const { session } = useSession(daemonId, sessionId)
  const elsewhere = useMemo(() => (session ? setOffBy(all, daemonId, session) : []), [all, daemonId, session])
  const [open, setOpen] = useState<OpenTrigger | null>(null)
  const [making, setMaking] = useState(false)
  return {
    entries,
    opened: open !== null || making,
    title: 'Triggers',
    actions: (
      <Button variant="outline" size="sm" onClick={() => setMaking(true)}>
        <Plus /> New
      </Button>
    ),
    list: (
      <>
        <Blocks
          entries={entries}
          empty={
            <>
              {elsewhere.length ? null : <p className={ink.hint}>No triggers yet</p>}
              <AskItsAgent daemonId={daemonId} sessionId={sessionId} />
            </>
          }
          onOpen={setOpen}
        />
        <Elsewhere daemonId={daemonId} name={session?.name ?? ''} groups={elsewhere} onOpen={setOpen} />
      </>
    ),
    over: (
      <>
        <OpenedTrigger entries={all} open={open} onChange={setOpen} />
        {making && daemon ? <TriggerEditor hubs={[daemon]} to={sessionId} onClose={() => setMaking(false)} /> : null}
      </>
    ),
  }
}

/** The sheet, opened from the session's menu. */
export function SessionTriggersDialog({ daemonId, sessionId, onClose }: { daemonId: string; sessionId: string; onClose: () => void }) {
  const { title, actions, list, over } = useSheet(daemonId, sessionId)
  return (
    <>
      <Dialog open onOpenChange={(open) => !open && onClose()}>
        <DialogContent title={title} actions={actions}>
          {list}
        </DialogContent>
      </Dialog>
      {over}
    </>
  )
}

/** The clock for a session's header, while one of its timers will go off or paused itself; nothing otherwise. It stays as
 *  long as what was opened from it is open: the last timer paused in its sheet does not take the sheet away. */
export function useSessionClock(daemonId: string, sessionId: string) {
  const due = hasClock(useSessionTriggers(daemonId, sessionId))
  const [held, setHeld] = useState(false)
  if (!due && !held) return undefined
  return <SessionClock key={`${daemonId}/${sessionId}`} daemonId={daemonId} sessionId={sessionId} due={due} onHeld={setHeld} />
}

/** A moment without a time (a run has just ended, the next is not told yet) keeps the last, so that nothing beside it
 *  moves. */
function SessionClock({
  daemonId,
  sessionId,
  due,
  onHeld,
}: {
  daemonId: string
  sessionId: string
  due: boolean
  onHeld: (held: boolean) => void
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  const now = useNow()
  const { entries, title, actions, list, over, opened } = useSheet(daemonId, sessionId)
  const [sheet, setSheet] = useState(false)
  useEffect(() => {
    onHeld(sheet || opened)
    return () => onHeld(false)
  }, [sheet, opened, onHeld])
  const said = clockSaid(
    entries.map((e) => e.trigger),
    now,
  )
  const [kept, setKept] = useState<ClockSaid | null>(said)
  if (said && (said.words !== kept?.words || said.label !== kept.label)) setKept(said)
  const shown = said ?? (due ? kept : null) ?? { words: '', label: 'Triggers', asks: false, sign: 'clock' as const }
  const count = countOf(entries)
  return (
    <>
      <Popover
        title={title}
        actions={actions}
        align="end"
        onOpenChange={setSheet}
        trigger={
          <HeaderClock label={shown.label} icon={<TriggerSign kind={shown.sign} className="size-3 shrink-0" />}>
            {shown.words ? <span className={cn(shown.asks && ink.asking, ink.count)}>{shown.words}</span> : null}
            {!phone && count > 1 ? <span className={ink.count}>· {count}</span> : null}
          </HeaderClock>
        }
      >
        {list}
      </Popover>
      {over}
    </>
  )
}
