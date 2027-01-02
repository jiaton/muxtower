import { Link } from '@tanstack/react-router'
import { AlarmClock, Clock, Folder, Gauge, GitCompareArrows, GitFork, Monitor, Timer, UserRound, WifiOff } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { ago } from '@/lib/time'
import { DIALOG_KIND, dialogReason, errorWords, runtimeLabel } from '@/lib/agent-state'
import { continuesOf, isQuiet, markState, promptOf, rowLine } from '@/lib/continues'
import type { Belongings } from '../model/belongs'
import { folderLeast, wholeName, type FolderSplit } from '../model/folder-split'
import {
  agentOf,
  folderName,
  folderOf,
  isAssistant,
  machineShown,
  markOf,
  NO_ENVIRONMENT,
  type SessionEntry,
  sourceKindOf,
  sourceOf,
} from '../model/facets'
import { alsoWritingText } from '../model/writes'
import { AgentMark } from './agent-mark'
import { AUTO_READ, NOTIFY_LEVELS } from './notify-items'
import { sourceKind } from './source-icon'
import { StatusSquare } from '@/components/ui/status-icon'
import { AvatarTile, isAvatarPress } from '@/components/ui/avatar-tile'
import { CutHead, FitLine, type FitRank } from '@/components/ui/fit-line'
import { IconChip, IconTag, MarkCardItem, MarkStrip, type MarkItem } from '@/components/ui/icon-chip'
import type { Continues, Session, SessionContext } from '@/lib/api/types'
import { listRow, listRowBelow, listRowWide } from '@/components/ui/list-row'
import { ink, listItem, look } from '@/components/ui/intents'
import { useHasActiveTimer } from '@/features/triggers/api/session-index'
import { needsYou } from '@/lib/needs-you'
import { ringOf, usageTipOf } from '../model/usage'
import { useNow } from '@/lib/use-now'
import { UsageDialog } from './usage-dialog'

export interface RowContext {
  /** In a drawer: a session opened replaces the page the drawer opened on (whose Back closed it). */
  replace?: boolean
  /** The list is already narrowed to one device / folder / source: do not repeat it on every row. */
  hideDevice?: boolean
  hideFolder?: boolean
  hideSource?: boolean
  /** Sessions run as more than one account: say which this one runs as (a mark in the name line). */
  showAccount?: boolean
  /** Listed under the session it was forked from: the tree already says it is a fork. */
  nested?: boolean
  /** Only rows under a role heading show a compact project label. */
  projectTag?: boolean
  /** Where each session belongs, among every known one (`belongingsOf`): what the project tag says. */
  places?: Belongings
  /** Each session's folder name against its siblings' (`folderSplitsOf`): the part they share gives way first. */
  folders?: (entry: SessionEntry) => FolderSplit | null
}

/** What a session asks: its title ("Allow Bash?") for the row's third line, and the block under, which shows it as it came.
 *  Without a title nothing can be answered here: the third line says what is asked, as any row's, with some room under it. */
export interface RowAsks {
  title: string | null
  block: ReactNode
}

/** One line of Markdown as plain text: no emphasis marks, code ticks or heading hashes. */
const plain = (text: string) =>
  text
    .replace(/^#+\s+/gm, '')
    .replace(/\*\*|__|`/g, '')
    .replace(/\s+/g, ' ')
    .trim()

/** The role and folder line's fields, the first to give way first: a long worktree folder is cut (the part it
 *  shares with its siblings first, `CutHead`) down to its icon and its first `FOLDER_KEEPS` characters of what
 *  tells it apart (`folderLeast`) before the role, which says more about the session, gives up any of its room. */
const placeFit = (folder: FolderSplit | null): readonly FitRank[] => [
  ...(folder ? [{ key: 'folder', least: folderLeast(folder) }] : []),
  { key: 'role', least: 1.25 }, // the last to give way: cut only once the folder is at its least
]

/** What the agent is asking, or else what it did last, in one line. */
function lineOf({ session }: SessionEntry): { text: string; asking: boolean } | null {
  const pending = promptOf(session)
  if (pending?.kind === DIALOG_KIND) {
    const reason = dialogReason(runtimeLabel(session))
    return { text: pending.detail ? `${reason}: ${pending.detail}` : reason, asking: true }
  }
  if (pending?.state === 'error') return { text: [errorWords(pending).title, pending.detail].filter(Boolean).join(': '), asking: true }
  if (pending?.detail || pending?.tool_name) return { text: [pending.tool_name, pending.detail].filter(Boolean).join(': '), asking: true }
  const trigger = session.trigger_approvals?.[0]
  if (trigger)
    return { text: `Trigger approval: ${trigger.name}${trigger.instruction ? ` · ${plain(trigger.instruction)}` : ''}`, asking: true }
  const said = session.summary?.needs || session.summary?.detail || session.summary?.recent || session.last_message
  return said ? { text: plain(said), asking: false } : null
}

/** In place of that, at a usage limit it goes on from: when it does, in fewer words where the row's line (its container) is
 *  narrow; or that it has not, and needs the owner (`asking`). */
function LimitLine({ continues, asking }: { continues: Continues; asking: boolean }) {
  const { whole, short } = rowLine(continues, useNow())
  return (
    <span className={cn(asking ? ink.asking : ink.hint, 'flex min-w-0 flex-1 items-baseline gap-1')}>
      {isQuiet(continues) ? <Clock aria-hidden className="size-3.5 shrink-0 self-center" /> : null}
      <span className={cn('truncate', short !== whole && '@max-[19rem]:hidden')}>{whole}</span>
      {short === whole ? null : <span className="truncate @min-[19rem]:hidden">{short}</span>}
    </span>
  )
}

/** One session in a list: an avatar (its agent's mark, its state on the corner, how full its context is
 *  along the bottom), then three lines: its name with its marks, the device it runs on and its source;
 *  its role and folder; and what it says or asks, with when. The marks are icons that open into their words
 *  (`IconChip`). `children` is a slot under it (its side chats and forks). `asks`: what it asks stands in a block of its own
 *  under it, as wide as the row, before those; the third line then says only what it is. */
export function SessionRow({
  entry,
  selected,
  context = {},
  asks,
  children,
}: {
  entry: SessionEntry
  selected?: boolean
  context?: RowContext
  asks?: RowAsks
  children?: ReactNode
}) {
  const { daemon, session } = entry
  const folder = folderOf(session)
  const place = context.hideFolder || !folder ? null : (context.folders?.(entry) ?? wholeName(folderName(folder)))
  const continues = continuesOf(session)
  const loud = !!continues && !isQuiet(continues)
  const line = loud ? null : asks?.title ? { text: asks.title, asking: true } : lineOf(entry)
  const limit = line?.asking ? null : continues // what it asks (a trigger's approval) comes before when it goes on
  const role = session.team_role?.trim()
  // Near where its agent compacts: a bar along the avatar, which then opens the session's usage rather
  // than the session.
  const ring = ringOf(session.context)
  const [focused, setFocused] = useState(false)
  const [usage, setUsage] = useState(false)
  const source = sourceOf(session)
  const kind = sourceKind(sourceKindOf(session), source)
  const marks = marksOf(session, context, useHasActiveTimer(daemon.id, session.id))
  // Cap the tag against the space left after the marks, even in a narrow docked list.
  const project = context.projectTag && context.places?.(entry).name
  // When several projects share an owner, keep the repository visible before its prefix.
  const split = project ? project.lastIndexOf('/') + 1 : 0
  const name = (
    <span data-row-name className={cn('min-w-0 flex-1 truncate', session.unread || needsYou(session) ? ink.emphasis : ink.strong)}>
      {session.name}
    </span>
  )
  const device = context.hideDevice ? null : (machineShown(session) ?? NO_ENVIRONMENT)

  return (
    <div className={listItem({ selected, dim: session.offline })}>
      <Link
        to="/d/$daemonId/s/$sessionId"
        params={{ daemonId: daemon.id, sessionId: session.id }}
        search={true}
        replace={context.replace}
        aria-current={selected ? 'page' : undefined}
        data-row-link
        className={listRow()}
        onFocus={(e) => setFocused(e.currentTarget.matches(':focus-visible'))}
        onBlur={() => setFocused(false)}
        onClick={(e) => {
          if (!ring || !isAvatarPress(e.target)) return
          e.preventDefault()
          setUsage(true)
        }}
      >
        <AvatarTile
          corner={<StatusSquare state={markState(session)} assistant={isAssistant(session)} unread={session.unread} />}
          bar={ring ? { value: ring.percent, tone: ring.tone, label: ring.label } : null}
          tip={session.context ? <UsageTip context={session.context} /> : null}
          accent={isAssistant(session)} // the concierge: set apart, as its row was before the cards
        >
          <AgentMark agent={agentOf(session)} mark={markOf(entry)} tile />
        </AvatarTile>
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div data-row-line="name" className="relative flex h-5 items-center gap-1">
            {project ? (
              <span className="flex min-w-0 flex-1 items-center gap-1">
                {name}
                <span className={`${look.tag} flex min-w-0 max-w-[min(40%,10rem)]`} title={project}>
                  <span className="truncate">{project.slice(0, split)}</span>
                  <span className="max-w-full shrink-0 truncate">{project.slice(split)}</span>
                </span>
              </span>
            ) : (
              name
            )}
            <MarkStrip
              focused={focused}
              items={[...marks, ...(device ? [{ icon: Monitor, label: `Machine: ${device}` }] : []), ...(context.hideSource ? [] : [kind])]}
              more={session.context ? <UsageTip context={session.context} /> : null}
            >
              {marks.map((m) => (
                <IconChip key={m.label} icon={m.icon} label={m.label} detail={m.detail} />
              ))}
              {device ? <IconTag icon={Monitor}>{device}</IconTag> : null}
              {context.hideSource ? null : <IconChip icon={kind.icon} label={kind.label} />}
            </MarkStrip>
          </div>
          <FitLine
            data-row-line="place"
            className="h-5"
            ranks={placeFit(place)}
            fields={[
              {
                key: 'role',
                className: role ? ink.hint : ink.faint,
                children: role || (isAssistant(session) ? 'concierge' : 'No role'),
              },
              ...(!place
                ? []
                : [
                    {
                      key: 'folder',
                      end: true,
                      className: ink.meta,
                      icon: <Folder aria-hidden className="size-3 shrink-0" />,
                      children: <CutHead head={place.head} tail={place.tail} />,
                      whole: folder,
                    },
                  ]),
            ]}
          />
          <div data-row-line="said" className={cn('flex h-5 items-baseline gap-2', limit && '@container')}>
            {limit ? (
              <LimitLine continues={limit} asking={loud && needsYou(session)} />
            ) : (
              <span className={cn('min-w-0 flex-1 truncate', line?.asking ? ink.asking : ink.hint)}>{line?.text}</span>
            )}
            <time
              // Where the row's ⋯ shows (pointed at, focused, its menu open), it takes the time's place.
              className={cn(
                session.unread ? ink.noteAccent : ink.meta,
                ink.count,
                'shrink-0 pointer-fine:group-focus-within:invisible pointer-fine:group-hover:invisible pointer-fine:group-has-[[data-state=open]]:invisible',
              )}
              dateTime={session.updated_at}
              title={new Date(session.updated_at).toLocaleString()}
            >
              {ago(session.updated_at)}
            </time>
          </div>
        </div>
      </Link>
      {asks?.title ? <div className={listRowWide}>{asks.block}</div> : null}
      {children || (asks && !asks.title) ? (
        <div className={listRowBelow}>
          {asks?.title ? null : asks?.block}
          {children}
        </div>
      ) : null}
      {usage ? <UsageDialog daemonId={daemon.id} session={session} onClose={() => setUsage(false)} /> : null}
    </div>
  )
}

/** How full the context is and the prompt cache's countdown, one line each (the avatar's tip, the keyboard's
 *  card), counted down once a minute while shown. */
function UsageTip({ context }: { context: SessionContext }) {
  const tip = usageTipOf(context, useNow(60_000))
  if (!tip) return null
  return (
    <>
      <MarkCardItem icon={Gauge}>{tip.context}</MarkCardItem>
      <MarkCardItem icon={Timer}>{tip.cache}</MarkCardItem>
    </>
  )
}

/** The name line's marks, each an icon that opens into its words: a timer that will go off, being out of reach, who else writes in
 *  its worktree (the files on hover), its notifications when quieter than all, marking read automatically,
 *  a fork's, and the account it runs as where accounts differ. */
function marksOf(session: Session, context: RowContext, timer: boolean): (MarkItem & { detail?: string })[] {
  const writing = alsoWritingText(session)
  const quieter = session.notify !== 'all' ? NOTIFY_LEVELS.find((l) => l.level === session.notify) : undefined
  const fork = session.fork_of && !context.nested ? (session.side_chat ? 'Side chat' : 'Fork') : null
  return [
    timer ? { icon: AlarmClock, label: 'Has a timer' } : null,
    session.offline ? { icon: WifiOff, label: 'Offline' } : null,
    writing ? { icon: GitCompareArrows, label: writing.split('\n')[0]!, detail: writing } : null,
    quieter ? { icon: quieter.icon, label: `Notifications: ${quieter.label}` } : null,
    session.auto_read ? { icon: AUTO_READ.icon, label: AUTO_READ.label } : null,
    fork ? { icon: GitFork, label: fork } : null,
    context.showAccount && session.account ? { icon: UserRound, label: `Account: ${session.account}` } : null,
  ].filter((m) => m !== null)
}
