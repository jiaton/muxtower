import type { ConversationItem, TeamSender, TeamSenderKind, TriggerRun } from '@/lib/api/types'
import { toldText } from '@/features/triggers/model/events'
import { runKey } from '@/features/triggers/model/run-key'
import { RESULT_WORDS } from '@/features/triggers/model/timing'
import type { Row } from './rows'
import { clock, dayLabel, timeOf } from './times'

/** What folds, by who sent it (`team.kind`): a teammate's task or message, muxtower's event (a watched
 *  session's, the concierge's), a trigger's delivery. The owner has not decided whether triggers count: to
 *  show their deliveries as the owner's prompts are shown, take 'trigger' out of this line. */
const FOLDED: ReadonlySet<TeamSenderKind> = new Set<TeamSenderKind>(['teammate', 'event', 'trigger'])

/** What the hub says of a run: how it ended, and the sessions it tells of. */
export type RunSaid = Pick<TriggerRun, 'result' | 'told'>
/** The same of a session's runs, by `runKey`. */
export type RunResults = ReadonlyMap<string, RunSaid>

/** "nothing new"; of one set off by sessions first whose doing it tells of: "3 sessions finished", and how it ended only
 *  where it did not just finish: "builder failed · nothing new". */
export const runSaid = ({ result, told }: RunSaid): string =>
  [toldText(told), result && !(told && result === 'finished') ? RESULT_WORDS[result] : ''].filter(Boolean).join(' · ')

/** Who a prompt is from, when it is not the owner's own words and folds: the daemon's `team`, never the text.
 *  A daemon from before `kind` marks teammates only, and says no kind. */
export function senderOf(item: ConversationItem): TeamSender | undefined {
  const team = item.kind === 'prompt' ? item.team : undefined
  return team && FOLDED.has((team.kind as TeamSenderKind | undefined) ?? 'teammate') ? team : undefined
}

/** A timer's run, as its message's first line says it: the head and "Run 7,", whatever follows ("planned 14:10.", "asked for
 *  now."); null for any other. `daemon/tests/trigger_runs.json` has the lines. */
export function runOf(item: ConversationItem): { name: string; number: number } | null {
  if (item.kind !== 'prompt' || item.team?.kind !== 'trigger') return null
  const number = /^Run (\d+),/.exec(teamBody(item))?.[1]
  return number ? { name: item.team.name, number: Number(number) } : null
}

/** What a sender's turn is made of. */
const TURN: ReadonlySet<ConversationItem['kind']> = new Set<ConversationItem['kind']>(['prompt', 'thinking', 'reply', 'tool'])

/** Team traffic, told from what the daemon says, never from the words: a prompt is team traffic when it
 *  carries `team` (muxtower's own head on it, written by the daemon: a teammate's task or message, an
 *  event, a trigger's delivery: everything the owner did not send), and the agent's replies and tool calls
 *  after it, until the next prompt, are that sender's turn. The owner's prompts (typed, or their Todo handing
 *  an item over) and their turns, approvals, questions and files shared with the owner never are. Each item
 *  of team traffic, by seq, with whose turn it is. */
export function teamSenders(items: ConversationItem[]): Map<number, string> {
  const out = new Map<number, string>()
  let turn: string | null = null
  for (const item of items) {
    if (item.kind === 'prompt') turn = senderOf(item)?.name ?? null
    if (turn === null) continue
    if (TURN.has(item.kind)) out.set(item.seq, turn)
  }
  return out
}

/** A run of team traffic folded into one row: what is in it (`rows`, in order), who it was with, when, and
 *  the first words of its first and last messages (an event's only when it has nothing else). `atEnd`: nothing came after it but its last reply
 *  (yet), so it may still be going on. */
export interface TeamGroup {
  items: ConversationItem[]
  rows: Row[]
  names: string[]
  messages: number
  from?: Date
  to?: Date
  gist: string[]
  /** it is runs of one timer and nothing else */
  runs: NonNullable<ReturnType<typeof runOf>>[]
  atEnd: boolean
}

const GIST_WORDS = 5
const GIST_CHARS = 36

/** A sender's words, past the head muxtower put on them. */
export const teamBody = (item: ConversationItem) => (item.text ?? '').slice(item.team?.body_at ?? 0).trim()

/** The first words of a message, on one line, cut between words. */
export function firstWords(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  const words = flat.split(' ').slice(0, GIST_WORDS)
  while (words.length > 1 && words.join(' ').length > GIST_CHARS) words.pop()
  const out = words.join(' ').slice(0, GIST_CHARS)
  return out.length < flat.length ? `${out.replace(/[,;:.]$/, '')}…` : out
}

/** A run as a group, and its last item when that is a reply: what the agent said last, to the owner, stays
 *  shown under the group. A run that is that reply alone is no group. */
export function teamGroup(
  run: ConversationItem[],
  senders: Map<number, string>,
  atEnd: boolean,
  rowsOf: (items: ConversationItem[]) => Row[],
): { group?: TeamGroup; last?: ConversationItem } {
  const tail = run[run.length - 1]
  const last = tail?.kind === 'reply' ? tail : undefined
  const items = last ? run.slice(0, -1) : run
  if (!items.length) return { last }
  const prompts = items.filter((i) => i.kind === 'prompt')
  const times = items.map((i) => timeOf(i.at)).filter((d): d is Date => !!d)
  // An event's line is muxtower's ids and fields: someone's words say more, when the run has any.
  const worded = prompts.filter((p) => senderOf(p)?.kind !== 'event')
  const said = worded.length ? worded : prompts
  const runs = prompts.map(runOf).filter((r) => r !== null)
  const gist = [...new Set([said[0], said[said.length - 1]].filter((p) => !!p).map((p) => firstWords(teamBody(p))))]
  return {
    group: {
      items,
      rows: rowsOf(items),
      names: [...new Set(items.map((i) => senders.get(i.seq)!))],
      messages: prompts.length,
      from: times[0],
      to: times[times.length - 1],
      gist: gist.filter(Boolean),
      runs: runs.length === prompts.length && new Set(runs.map((r) => r.name)).size === 1 ? runs : [],
      atEnd,
    },
    last,
  }
}

const MAX_NAMES = 3

/** "check-ci · run 7", "check-ci · runs 5–7". */
function runsTitle(runs: TeamGroup['runs']): string {
  const [first, last] = [runs[0]!, runs.at(-1)!]
  return `${first.name} · ${runs.length > 1 ? `runs ${first.number}–${last.number}` : `run ${first.number}`}`
}

/** "3 messages · muxtower, docs", a timer's runs by their numbers (a run with no message in it, the rest of a turn an approval cut: "Team
 *  work · docs"). */
export function teamTitle(group: TeamGroup): string {
  if (group.runs.length) return runsTitle(group.runs)
  const shown = group.names.slice(0, MAX_NAMES).join(', ')
  const more = group.names.length > MAX_NAMES ? ` +${group.names.length - MAX_NAMES}` : ''
  const what = group.messages ? `${group.messages} message${group.messages === 1 ? '' : 's'}` : 'Team work'
  return `${what} · ${shown}${more}`
}

/** How a timer's runs ended, equal ones in a row as one: "nothing new ×2, finished"; of one alone all that is said of it
 *  (`runSaid`). Empty where the hub says nothing. */
export function runsLine(group: TeamGroup, inProgress: boolean, results: RunResults): string {
  const ends: { words: string; times: number }[] = []
  const alone = group.runs.length === 1
  for (const { name, number } of group.runs) {
    const said = results.get(runKey(name, number))
    const words = said && (alone ? runSaid(said) : said.result && RESULT_WORDS[said.result])
    if (!words) continue
    const last = ends.at(-1)
    if (last?.words === words) last.times++
    else ends.push({ words, times: 1 })
  }
  return [ends.map((e) => (e.times > 1 ? `${e.words} ×${e.times}` : e.words)).join(', '), inProgress ? 'in progress' : '']
    .filter(Boolean)
    .join(' · ')
}

/** "14:02–14:40 · “Review the branch…” … “Merged, tag…”" (and "in progress" while it goes on); a run over
 *  more than one day names them: "Yesterday 22:58 – Today 09:10". */
export function teamLine(group: TeamGroup, inProgress: boolean, now = new Date()): string {
  const { from, to } = group
  const sameDay = from && to && from.toDateString() === to.toDateString()
  const when = !from || !to ? '' : clock(from) === clock(to) && sameDay ? clock(from)
    : sameDay ? `${clock(from)}–${clock(to)}` : `${dayLabel(from, now)} ${clock(from)} – ${dayLabel(to, now)} ${clock(to)}` // prettier-ignore
  const gist = group.gist.map((g) => `“${g}”`).join(' … ')
  return [when, gist, inProgress ? 'in progress' : ''].filter(Boolean).join(' · ')
}

/** The group key of a row (its first item's seq: a run grows at its end). */
export const teamKey = (group: TeamGroup) => `g${group.items[0]!.seq}`

/** Whether a group holds the item `seq`. */
export const groupHas = (group: TeamGroup, seq: number) => group.items.some((i) => i.seq === seq)
