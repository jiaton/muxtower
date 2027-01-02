import { ArrowDown, MessagesSquare } from 'lucide-react'
import { Component, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { threads } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import type { ShownOutgoing } from '@/lib/outbox'
import { conversationMedia, nextReply } from '../model/gallery'
import { conversationEntries, entryKey, estimateEntry, rowKey, type Entry } from '../model/entries'
import { sameItemIn } from '../model/place'
import { conversationRows, lastRun, type Row } from '../model/rows'
import { ConversationGallery } from './conversation-images'
import { type ConversationSource, ItemView, type QueuedOffer, OutgoingView, ToolRun, WaitingPrompt } from './conversation-items'
import { LinkedFiles } from './linked-file'
import { NextStepCard } from './next-step-card'
import { TeamCardPart, TeamGroupRow, TeamPrompt } from './team-group'
import { groupHas, runOf, senderOf, teamKey, type RunResults } from '../model/team'
import { useTeamOpen } from '../team-open'
import { ink, look } from '@/components/ui/intents'
import { cn } from '@/lib/cn'
import { Banner } from '@/components/ui/banner'
import { EmptyState } from '@/components/ui/empty-state'
import { useHoldSelection } from '@/components/ui/use-hold-selection'
import { TimeCard } from '@/components/ui/time-card'
import { TimeDivider } from '@/components/ui/time-divider'
import { VirtualRows, type VirtualRowsHandle } from '@/components/ui/virtual-rows'
import { fullTime, timeMarks, type Mark } from '../model/times'
import { runKey } from '@/features/triggers/model/run-key'
import { useToday } from '../hooks/use-today'

const BOTTOM_SLACK = 24
const NO_RESULTS: RunResults = new Map()
const FOUND_MS = 2500 // how long the item a search led to stays outlined

export { SEND_AGAIN_MS, type ConversationSource } from './conversation-items'
// What the view works out from a conversation's items, kept by the items' array (the query keeps it while
// nothing changes): a conversation opened again does not work it out again over its 400 items.
const rowsOf = new WeakMap<ConversationItem[], Row[]>()
const marksOf = new WeakMap<Row[], { today: string; marks: ReturnType<typeof timeMarks> }>()
const mediaOf = new WeakMap<ConversationItem[], ReturnType<typeof conversationMedia>>()
function byItems<T>(cache: WeakMap<ConversationItem[], T>, items: ConversationItem[], make: (items: ConversationItem[]) => T): T {
  let made = cache.get(items)
  if (made === undefined) cache.set(items, (made = make(items)))
  return made
}

/** Whether a row shows the item `seq` (a tool run: any of its calls; a team group's header none: its rows,
 *  open, do). */
const rowHas = (row: Row, seq: number) =>
  row.kind === 'team' ? false : row.kind === 'tools' ? row.items.some((t) => t.seq === seq) : row.item.seq === seq

/** What a row is known by: its first item. */
const itemOf = (row: Row) => (row.kind === 'team' ? row.group.items[0]! : row.kind === 'tools' ? row.items[0]! : row.item)

/** Calls `look` when `of` changes, before the page does: only a class component is told then. */
class BeforeChange extends Component<{ of: unknown; look: () => void }> {
  override getSnapshotBeforeUpdate(before: { of: unknown }) {
    if (before.of !== this.props.of) this.props.look()
    return null
  }
  override componentDidUpdate() {} // React asks for it beside the other
  override render() {
    return null
  }
}

/** The conversation as readable text: prompts, replies, folded tool runs, prompts to answer, then what
 *  was sent and is not in it yet (`pending`), or else the next step the agent offers (`onReply` sends a
 *  pick). The images items show come from `source`, under them. Follows new items while at the bottom;
 *  holds still while the reader is scrolled up. */
export function ConversationView({
  items,
  pending = [],
  onDismiss,
  onResend,
  onReply,
  source,
  focus,
  earlier,
  sessionName,
  waiting = 'Not taken in yet',
  onSendAgain,
  queued,
  working = false,
  results = NO_RESULTS,
  loaded = true,
  onShowTerminal,
}: {
  items: ConversationItem[]
  pending?: ShownOutgoing[]
  onDismiss?: (id: string) => void
  onResend?: (message: ShownOutgoing, boxUnseenOk?: boolean) => void
  onReply?: (text: string) => void
  source?: ConversationSource
  /** The item a search led to: scrolled to and outlined for a moment, shown whole. */
  focus?: number
  /** Showing an earlier part (from `focus` on), not the latest: what takes it back to the latest. */
  earlier?: () => void
  /** Said of a message held while the session shows a dialog. */
  sessionName?: string
  /** Said under a message the agent has not taken in yet (a `pending` prompt). */
  waiting?: string
  /** Sends a message that was not taken in again. */
  onSendAgain?: (text: string) => void
  /** What the queued messages offer, under the last of them: they go in together. */
  queued?: QueuedOffer
  /** The agent is at work: a team group at the end is still going on. */
  working?: boolean
  /** What its hub says of its triggers' runs: how each ended, and whose doing it tells of. */
  results?: RunResults
  /** Its items were read (an empty conversation then says so; while they load, nothing is said). */
  loaded?: boolean
  /** The session has a terminal too: an empty conversation offers it (an agent stuck on its start screen shows
   *  why there, a model picker or a sign-in error). */
  onShowTerminal?: () => void
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const list = useRef<VirtualRowsHandle>(null)
  const [focused, setFocused] = useState<number | undefined>(undefined)
  const outlined = focus === undefined ? undefined : focused // the search over (or its number another item's): none
  const [behind, setBehind] = useState(false)
  const shown = useMemo(() => byItems(rowsOf, items, conversationRows), [items])
  const saidOf = (item: ConversationItem) => {
    const run = runOf(item)
    return run ? results.get(runKey(run.name, run.number)) : undefined
  }
  // Days and pauses, worked out again only when the items change (or the day does: "Today" moves on).
  const today = useToday()
  const marks = useMemo(() => {
    const kept = marksOf.get(shown)
    if (kept?.today === today) return kept.marks
    const made = timeMarks(shown, new Date(today))
    marksOf.set(shown, { today, marks: made })
    return made
  }, [shown, today])
  // Team groups, closed unless the reader opened one here (kept per session on this device), or a search led
  // into it: that one opens in the same render the list is made in, so the jump lands once, on its row.
  // Keyed by the agent's conversation too (`threads`, read with the items): after a /clear, seqs start again. And by
  // its numbering, as all that is kept by a row's key is (`named`): numbered anew, a seq is another item's.
  const numbering = source?.numbering ?? null
  const named = useCallback((key: string) => (numbering ? `${numbering}/${key}` : key), [numbering])
  const groupPrefix = useMemo(() => {
    if (!source) return ''
    const session = `${source.daemonId}/${source.sessionId}`
    const thread = threads.get(session)
    return `${session}/${thread ? `${thread}/` : ''}${named('')}`
  }, [source?.daemonId, source?.sessionId, named, items]) // eslint-disable-line react-hooks/exhaustive-deps -- `threads` is set as the items are read
  const openKeys = useTeamOpen((s) => s.open)
  const setGroupOpen = useTeamOpen((s) => s.set)
  const focusGroup = useMemo(() => {
    const row = focus === undefined ? undefined : shown.find((r) => r.kind === 'team' && groupHas(r.group, focus))
    return row?.kind === 'team' ? teamKey(row.group) : undefined
  }, [shown, focus])
  const [ledInto, setLedInto] = useState<string | undefined>(undefined)
  const forced = focusGroup !== undefined && ledInto !== `${focus}:${focusGroup}` ? focusGroup : undefined
  useEffect(() => {
    if (focusGroup === undefined) return
    setGroupOpen(groupPrefix + focusGroup, true) // kept open from now on: the reader may close it again
    setLedInto(`${focus}:${focusGroup}`)
  }, [focus, focusGroup, groupPrefix, setGroupOpen])
  const isOpen = useMemo(() => {
    const open = new Set(openKeys)
    return (key: string) => key === forced || open.has(groupPrefix + key)
  }, [openKeys, forced, groupPrefix])
  const entries = useMemo(() => conversationEntries(shown, marks, pending, !!earlier, isOpen), [shown, marks, pending, earlier, isOpen])
  // Text selected while the phone's keyboard goes down (or comes up for Reply) stays under the finger.
  const { release, holding } = useHoldSelection(
    scroller,
    useCallback(() => list.current?.stay(), []),
  )
  // What the reader opened (tool runs, long prompts), by row: a row drawn again opens as it was left.
  const opened = useRef(new Set<string>())
  const wasOpened = (key: string) => opened.current.has(named(key))
  const toggle = useCallback(
    (key: string, open: boolean) => void (open ? opened.current.add(named(key)) : opened.current.delete(named(key))),
    [named],
  )

  // A run or a thought opened stays where it was tapped, at the conversation's end too. The entries as last drawn: a row
  // not drawn again (`memo`) holds an older callback, and its place in the list may have changed since.
  const drawn = useRef(entries)
  const drawnItems = useRef(items)
  useLayoutEffect(() => {
    drawn.current = entries
    drawnItems.current = items
  }, [entries, items])
  const openInPlace = (rowOf: string, key: string, open: boolean) => {
    toggle(key, open)
    const el = scroller.current
    const at = drawn.current.findIndex((entry) => entryKey(entry) === rowOf)
    const row = el?.querySelector(`[data-index="${at}"]`)
    if (open && el && row) list.current?.scrollToIndex(at, { top: row.getBoundingClientRect().top - el.getBoundingClientRect().top })
  }
  // A thought in a run, by the key it has as a row of its own: it stays open when it changes places.
  const thoughtIn = (run: string) => (item: ConversationItem) => {
    const key = rowKey({ kind: 'item', item })
    return { opened: wasOpened(key), onToggle: (open: boolean) => openInPlace(run, key, open) }
  }

  // Numbered anew, every row is another to the list: the reader is put back where they were, by the first item they saw
  // that is still there (`sameItemIn`), else at the end. In the same paint, so nothing is seen to move.
  const place = useRef<{ items: ConversationItem[]; seen: { item: ConversationItem; top: number }[] } | null>(null)
  const lookBefore = useCallback(() => {
    const el = scroller.current
    if (!el || !drawn.current.length) return // just opened
    const box = el.getBoundingClientRect()
    const seen = [...el.querySelectorAll<HTMLElement>('[data-index]')].flatMap((row) => {
      const { top, bottom } = row.getBoundingClientRect()
      const entry = drawn.current[Number(row.dataset.index)]
      return entry?.kind === 'row' && bottom > box.top && top < box.bottom ? [{ item: itemOf(entry.row), top: top - box.top }] : []
    })
    const atEnd = el.scrollHeight - el.clientHeight - el.scrollTop <= BOTTOM_SLACK
    place.current = { items: drawnItems.current, seen: atEnd ? [] : seen.sort((a, b) => a.top - b.top) }
  }, [])
  useLayoutEffect(() => {
    const was = place.current
    place.current = null
    if (!was || focus !== undefined) return
    for (const { item, top } of was.seen) {
      const seq = sameItemIn(was.items, item, items)?.seq
      const at =
        seq === undefined
          ? -1
          : entries.findIndex((e) => e.kind === 'row' && (rowHas(e.row, seq) || (e.row.kind === 'team' && groupHas(e.row.group, seq))))
      if (at >= 0) return list.current?.scrollToIndex(at, { top })
    }
    list.current?.scrollToEnd()
  }, [numbering]) // eslint-disable-line react-hooks/exhaustive-deps -- once, as the new items are first drawn

  useLayoutEffect(() => {
    if (focus === undefined && list.current && !list.current.followEnd(release)) setBehind(true)
  }, [items, pending.length, focus, release])

  // Led here by a search: to its item (drawn first, if it was not), outlined for a moment.
  const focusAt = focus === undefined ? -1 : entries.findIndex((e) => e.kind === 'row' && rowHas(e.row, focus))
  const hasFocus = focusAt >= 0
  useEffect(() => {
    if (!hasFocus) return
    setFocused(focus)
    const done = setTimeout(() => setFocused(undefined), FOUND_MS)
    return () => clearTimeout(done)
  }, [focus, hasFocus])
  useEffect(() => {
    if (focusAt >= 0) list.current?.scrollToIndex(focusAt, 'center')
  }, [focus, focusAt >= 0]) // eslint-disable-line react-hooks/exhaustive-deps -- once per search, not as items come
  const keep = useMemo(() => (focusAt >= 0 && focused !== undefined ? [focusAt] : undefined), [focusAt, focused])

  const collapse = (key: string, bottom: number, keyboard: boolean) => {
    const el = scroller.current
    if (el)
      list.current?.scrollToIndex(
        entries.findIndex((entry) => entryKey(entry) === key),
        {
          bottom: bottom - el.getBoundingClientRect().top,
          onLand: keyboard ? () => el.querySelector<HTMLElement>(`[data-team-group="${key}"]`)?.focus({ preventScroll: true }) : undefined,
        },
      )
    setGroupOpen(groupPrefix + key, false)
  }

  // The view follows the end while the reader is there, not led here by a search, nor selecting.
  const following = useCallback(() => focus === undefined && !holding(), [focus, holding])
  const reachedEnd = useCallback(() => setBehind(false), [])
  const keyOf = useCallback((i: number) => named(entryKey(entries[i]!)), [entries, named])
  const estimate = useCallback((i: number) => estimateEntry(entries[i]!), [entries])
  const lastQueued = pending.findLast((m) => m.state === 'queued')?.id
  const render = (i: number) => {
    const entry = entries[i]!
    if (entry.kind === 'earlier')
      return (
        <Banner
          tone="info"
          action={
            <Button size="sm" variant="ghost" onClick={earlier}>
              Back to the latest
            </Button>
          }
        >
          An earlier part of the conversation, from what was found.
        </Banner>
      )
    if (entry.kind === 'outgoing')
      return (
        <OutgoingView
          message={entry.message}
          onDismiss={onDismiss}
          onResend={onResend}
          sessionName={sessionName}
          queued={entry.message.id === lastQueued ? queued : undefined}
        />
      )
    const { row, mark } = entry
    const key = entryKey(entry)
    const next = entries[i + 1]
    const body = rowView(entry, key, mark, i)
    if (entry.group) {
      // An open group's row: a part of its card, the last one closing it.
      const last = next?.kind !== 'row' || next.group !== entry.group
      return (
        <TeamCardPart group={entry.group} last={last} collapse={collapse}>
          {body}
        </TeamCardPart>
      )
    }
    // A group's card stands a little apart from its neighbours (open, its last row closes it).
    const apart = row.kind === 'team' ? (isOpen(key) ? 'pt-1' : 'py-1') : undefined
    return <div className={cn('flex flex-col gap-3', apart)}>{body}</div>
  }
  // The side padding is each row's, not the scroller's: a pointer beside the text (a drag that runs past the
  // edge) is then over a row, and the selection ends at that row's line instead of the conversation's end.
  // `data-row-content`: where a row's content goes (its content box), for a check that measures against it.
  const padded = (i: number) => (
    <div data-row-content className="px-3">
      {render(i)}
    </div>
  )
  /** The reply right after a tool run, in the same group (`nextReply`), whatever was thought between. */
  const followingReply = (i: number, entry: Extract<Entry, { kind: 'row' }>) =>
    nextReply((at) => {
      const e = entries[at]
      return e?.kind === 'row' && e.group === entry.group ? e.row : undefined
    }, i + 1)
  const rowView = (entry: Extract<Entry, { kind: 'row' }>, key: string, mark: Mark | null, i: number) => {
    const { row } = entry
    return (
      <>
        {mark ? <TimeDivider label={mark.label} day={mark.kind === 'day'} full={() => fullTime(mark.at)} /> : null}
        {row.kind === 'team' ? (
          <TeamGroupRow
            group={row.group}
            open={isOpen(key)}
            inProgress={working && row.group.atEnd}
            results={results}
            onToggle={(open) => setGroupOpen(groupPrefix + key, open)}
          />
        ) : row.kind === 'tools' ? (
          <ToolRun
            run={row}
            live={working && !earlier && row === lastRun(shown)}
            thoughtOpened={thoughtIn(key)}
            source={source}
            followingReply={followingReply(i, entry)}
            opened={wasOpened(key)}
            onToggle={(open) => openInPlace(key, key, open)}
          />
        ) : row.kind === 'next' ? (
          <NextStepCard item={row.item} onReply={onReply} />
        ) : (
          <div
            data-seq={row.item.seq}
            data-time={(!mark && row.item.at) || undefined}
            data-time-side={row.item.kind === 'prompt' && !senderOf(row.item) ? 'end' : undefined}
          >
            {row.item.kind === 'prompt' && row.item.status === 'pending' ? (
              <WaitingPrompt item={row.item} waiting={waiting} onSendAgain={onSendAgain} />
            ) : senderOf(row.item) ? (
              <TeamPrompt
                item={row.item}
                said={saidOf(row.item)}
                alone={entry.group?.runs.length === 1}
                focused={row.item.seq === outlined}
                opened={wasOpened(key)}
                onToggle={(open) => toggle(key, open)}
              />
            ) : (
              <ItemView
                item={row.item}
                source={source}
                focused={row.item.seq === outlined}
                opened={wasOpened(key)}
                onToggle={(open) => (row.item.kind === 'thinking' ? openInPlace(key, key, open) : toggle(key, open))}
              />
            )}
          </div>
        )}
      </>
    )
  }

  // Every picture and video the conversation shows, shared ones too, in its order: one gallery (a tap on
  // any opens it there).
  const allMedia = useMemo(() => byItems(mediaOf, items, () => conversationMedia(shown)), [items, shown])
  const view = (
    <div className={`${look.surface} relative flex min-h-0 flex-1 flex-col overflow-hidden`}>
      <BeforeChange of={numbering} look={lookBefore} />
      <div
        ref={scroller}
        role="log"
        aria-label="Conversation"
        data-component="conversation"
        data-bounded // its items are kept to a bound (diagnostics measure growth without them)
        tabIndex={0}
        className={`${ink.body} relative min-h-0 flex-1 overflow-y-auto overscroll-y-contain`}
      >
        {entries.length === 0 && loaded ? (
          // None yet: a fresh agent before its first message (OpenCode makes its session only then), or one that
          // never had one. Calm, as a fresh Claude session looks: the first message fills it in.
          <div className="px-3 py-6">
            <EmptyState icon={<MessagesSquare />} title="No conversation yet">
              {onShowTerminal ? (
                <Button variant="link" size="sm" onClick={onShowTerminal}>
                  Show terminal
                </Button>
              ) : null}
            </EmptyState>
          </div>
        ) : null}
        <VirtualRows
          scroller={scroller}
          handle={list}
          count={entries.length}
          keyOf={keyOf}
          estimate={estimate}
          render={padded}
          keep={keep}
          atEnd={focus === undefined}
          endSlack={BOTTOM_SLACK}
          follow={following}
          onReachEnd={reachedEnd}
        />
        <TimeCard scroller={scroller} describe={fullTime} />
      </div>
      {behind ? (
        <Button
          size="sm"
          variant="secondary"
          floating
          className="absolute right-3 bottom-3"
          onClick={() => {
            release()
            list.current?.scrollToEnd()
            setBehind(false)
          }}
        >
          <ArrowDown /> New messages
        </Button>
      ) : null}
    </div>
  )
  return source ? (
    <ConversationGallery
      daemonId={source.daemonId}
      sessionId={source.sessionId}
      numbering={numbering}
      media={allMedia}
      latest={earlier ? undefined : items} // an older part (a search's) says nothing of what is new
    >
      <LinkedFiles daemonId={source.daemonId} sessionId={source.sessionId}>
        {view}
      </LinkedFiles>
    </ConversationGallery>
  ) : (
    view
  )
}
