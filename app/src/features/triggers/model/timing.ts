/** A trigger's times and results in a few words: when it goes off, its next time, its last run, its history. Every
 *  place that names them (the page, a session's sheet, the conversation) says them from here. */
import type { FiringOutcome, Session, Trigger, TriggerPlan, TriggerRun } from '@/lib/api/types'
import { clock } from '@/lib/time'
import { eventsText, HELD_BACK, toldText } from './events'
import { cityOf, dayAfter, here, isKnown, momentAt, sameClock, wallClock, zoneNote } from './zone'

type When = NonNullable<TriggerPlan['when']>
type Daily = Extract<When, { kind: 'daily' }>
type Ends = TriggerPlan['ends']

// Made once: a formatter built per call costs about a tenth of a millisecond.
const WEEKDAY = new Intl.DateTimeFormat('en-GB', { weekday: 'short' })
const DATE = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' })

const dayStart = (at: number) => new Date(at).setHours(0, 0, 0, 0)
/** How many days after today `at` is, by the calendar: negative before it. */
const daysFrom = (now: number, at: number) => Math.round((dayStart(at) - dayStart(now)) / 86_400_000)

/** A moment in this device's zone, its day named as far as it must be: "14:14", "yesterday 02:00", "tomorrow 09:00",
 *  "Mon 16:30" within the week, else "23 Dec 14:03". */
export const dayTime = (iso: string, now: number) => dayOf(iso, now) + clock(new Date(iso))

/** The day of it alone, with the space after it; empty for today. */
const dayOf = (iso: string, now: number) => dayName(daysFrom(now, Date.parse(iso)), Date.parse(iso))

/** A day `days` after today, `at` in it. */
function dayName(days: number, at: number | Date): string {
  if (days === 0) return ''
  if (days === 1) return 'tomorrow '
  if (days === -1) return 'yesterday '
  return `${(Math.abs(days) < 7 ? WEEKDAY : DATE).format(at)} `
}

/** The next time: how long until then while it is near ("in 4 min", "in 1 h 40 min"), else when ("17:20"). */
export function timeUntil(iso: string, now: number): string {
  const minutes = Math.round((Date.parse(iso) - now) / 60_000)
  if (minutes < 1) return 'now'
  if (minutes < 60) return `in ${minutes} min`
  if (minutes < 180) return `in ${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`
  return dayTime(iso, now)
}

export const DAY_NAMES = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' } as const
type Day = keyof typeof DAY_NAMES
const WEEK = Object.keys(DAY_NAMES) as Day[]

export function daysText(days: readonly (keyof typeof DAY_NAMES)[] | undefined): string {
  const on = WEEK.filter((d) => days?.includes(d))
  if (!on.length || on.length === 7) return 'every day'
  const key = on.join()
  if (key === 'mon,tue,wed,thu,fri') return 'weekdays'
  if (key === 'sat,sun') return 'weekends'
  return on.map((d) => DAY_NAMES[d]).join(', ')
}

export function everyText(seconds: number): string {
  if (seconds === 3600) return 'every hour'
  if (seconds % 3600 === 0) return `every ${seconds / 3600} h`
  if (seconds % 60 === 0) return `every ${seconds / 60} min`
  return `every ${seconds} s`
}

const noon = (day: string) => new Date(`${day}T12:00`)
const daysBetween = (from: string, to: string) => Math.round((Date.parse(to) - Date.parse(from)) / 86_400_000)

/** A schedule's time is by another clock than the reader's, so its words say both. Not one of every so many minutes, which
 *  is the same everywhere; and not in a zone this browser has no clock for. */
export const hasTwoClocks = ({ when, zone }: Pick<TriggerPlan, 'when' | 'zone'>, now: number, reader = here()) =>
  !!when && when.kind !== 'every' && isKnown(zone) && !sameClock(zone, reader, now)

/** When one on days goes off next, by its zone's clock; also for one that is paused or over. */
function nextOn({ time, days }: Daily, zone: string, now: number): number | null {
  let { day } = wallClock(now, zone)
  for (let n = 0; n <= 7; n++, day = dayAfter(day)) {
    const at = momentAt(day, time, zone)
    if (at !== null && at > now && (!days?.length || days.includes(WEEK[(noon(day).getDay() + 6) % 7]!))) return at
  }
  return null
}

/** Chosen days, each `by` days later: "Tue-Sat", "Sun, Tue". */
function daysMoved(days: readonly Day[], by: number): string {
  const on = WEEK.map((_, i) => days.includes(WEEK[(i - by + 7) % 7]!))
  const first = on.findIndex((is, i) => is && !on[(i + 6) % 7]) // the week goes round: Sunday to Thursday is one stretch
  const moved = WEEK.map((_, i) => (first + i) % 7).filter((i) => on[i])
  const names = moved.map((i) => DAY_NAMES[WEEK[i]!])
  return names.length > 2 && moved.at(-1) === (first + names.length - 1) % 7 ? `${names[0]}-${names.at(-1)}` : names.join(', ')
}

/** "weekdays 23:45 Los Angeles (Tue-Sat 02:45 here)". `at`: its next run, which the time here is that of, so that it is
 *  right over a change of summer time. */
function dailyOnBoth(when: Daily, zone: string, at: number | null, reader: string): string {
  const words = `${daysText(when.days)} ${when.time} ${cityOf(zone)}`
  if (at === null) return words
  const mine = wallClock(at, reader)
  const by = daysBetween(wallClock(at, zone).day, mine.day)
  const chosen = when.days?.length && when.days.length < 7 ? when.days : null // every day is every day here too
  return `${words} (${chosen && by ? `${daysMoved(chosen, by)} ` : ''}${mine.time} here)`
}

/** "once, Mon 23:00 Los Angeles (Tue 02:00 here)". "tomorrow" only where both clocks are on one day, now and then: else
 *  whose tomorrow would be open, and the days have their names. */
function onceOnBoth(at: number, zone: string, now: number, reader: string): string {
  const [there, mine] = [wallClock(at, zone), wallClock(at, reader)]
  const [dayThere, today] = [wallClock(now, zone).day, wallClock(now, reader).day]
  const near = Math.abs(daysBetween(dayThere, there.day)) < 7 && Math.abs(daysBetween(today, mine.day)) < 7
  const named = (day: string) => `${(near ? WEEKDAY : DATE).format(noon(day))} `
  const apart = there.day !== mine.day
  const day = apart || dayThere !== today ? named(there.day) : dayName(daysBetween(today, mine.day), noon(mine.day))
  return `once, ${day}${there.time} ${cityOf(zone)} (${apart ? named(mine.day) : ''}${mine.time} here)`
}

/** When it goes off: "once, 16:20", "every 10 min", "weekdays 09:00". Where its zone's clock is not the reader's, by that
 *  one with its city, and the time here. In a zone this browser has no clock for, only what is certain: one on days by its
 *  own time with the city, a moment by the time here. `next`: its next run, where the hub names one. */
export function whenText(when: When, zone: string, now: number, next?: string | null, reader = here()): string {
  if (when.kind === 'every') return everyText(when.seconds)
  const both = hasTwoClocks({ when, zone }, now, reader)
  if (when.kind === 'once') return both ? onceOnBoth(Date.parse(when.at), zone, now, reader) : `once, ${dayTime(when.at, now)}`
  if (both) return dailyOnBoth(when, zone, next ? Date.parse(next) : nextOn(when, zone, now), reader)
  return `${daysText(when.days)} ${when.time}${isKnown(zone) ? '' : ` ${cityOf(zone)}`}`
}

/** When a trigger goes off, as its line says it: a timer's schedule, whose doing it goes by, or that it waits for events
 *  from outside. A schedule the hub cannot read (a newer muxtower wrote it, or its zone is unknown there) is said as that. */
export function scheduleText({ plan, watched }: Pick<Trigger, 'plan' | 'watched'>, now: number): string {
  if (!plan) return 'from outside'
  if (plan.events) return eventsText(plan.events, watched)
  return plan.when ? whenText(plan.when, plan.zone, now, plan.next_at) : UNREADABLE
}
/** A schedule and its end: "every 10 min, until done". */
export function planText(t: Pick<Trigger, 'plan' | 'watched'>, now: number): string {
  const { plan } = t
  return [scheduleText(t, now), plan && !isUnreadable(t) ? endsText(plan.ends, zoneNote(plan.zone, now)) : ''].filter(Boolean).join(', ')
}
/** Its end apart from its schedule, for who decides on it: "never" too; empty for one that runs once. */
export function wholeEnd({ plan }: Pick<Trigger, 'plan'>, now: number): string {
  if (!plan || !(plan.events || (plan.when && runsADay(plan.when)))) return ''
  return endsText(plan.ends, zoneNote(plan.zone, now)) || 'never'
}
const UNREADABLE = "This muxtower can't read its schedule"

/** A timer whose schedule the hub cannot read: it does not run until it is given another. One that goes by what sessions
 *  do has no `when` either, and can be read. */
export const isUnreadable = ({ plan }: Pick<Trigger, 'plan'>) => !!plan && !plan.when && !plan.events

/** What sets it off, by the sign it has (`TriggerSign`): the clock, what a session does, or an event from outside. */
export type SignKind = 'clock' | 'session' | 'outside'
export const signOf = ({ plan }: Pick<Trigger, 'plan'>): SignKind => (!plan ? 'outside' : plan.events ? 'session' : 'clock')

/** How often it goes off in a day; 0 for one that does so once. */
export function runsADay(when: When): number {
  if (when.kind === 'every') return Math.round(86_400 / when.seconds)
  return when.kind === 'daily' ? 1 : 0
}

const runs = (n: number) => `${n} run${n === 1 ? '' : 's'}`

/** When a repeating one stops: "until done", "50 runs", "until 31 Jan"; empty for never. Its last day is one of its zone's:
 *  `city` names that where its clock is not the reader's (`zoneNote`). */
export function endsText(ends: Ends, city: string | null = null): string {
  const parts: string[] = []
  if (ends.when_done) parts.push('until done')
  if (ends.runs) parts.push(runs(ends.runs))
  if (ends.on) parts.push(['until', DATE.format(noon(ends.on)), city].filter(Boolean).join(' ')) // a day, no moment: noon is in it
  return parts.join(', ')
}

function endedText({ plan, watched }: Trigger): string {
  const { at, why } = plan!.ended!
  switch (why) {
    case 'runs':
      return `ended, ${runs(plan!.runs)}`
    case 'date':
      return `ended ${DATE.format(Date.parse(at))}`
    case 'archived':
      // all it waited for are gone; else the one that made it is
      return watched?.first.length && watched.first.every((s) => s.gone) ? 'ended, no session left' : 'ended, session archived'
    case 'once':
    case 'done':
      return 'done'
  }
}

/** A run's text is in its session and the agent is on it. */
const isGoing = (run: TriggerRun) => run.state === 'typing' || run.state === 'going'

/** A session, and when its owner last wrote there. */
type Written = Pick<Session, 'name' | 'owner_wrote_at'>
/** So long after the owner wrote in a session, a fresh start takes its conversation for done (the hub's rule). */
const QUIET_MS = 3_600_000
/** "15:05, once writer is quiet", in a row "15:05, once quiet": when a run that waits for quiet can go at the earliest, and
 *  for whom. Null: it waits for something else, or the session is not known here. */
function onceQuiet(run: TriggerRun, now: number, session?: Written): { words: string; short: string } | null {
  if (run.reason !== 'not_quiet' || !session) return null
  const from = session.owner_wrote_at ? Date.parse(session.owner_wrote_at) + QUIET_MS : 0
  const at = from > now ? `${dayTime(new Date(from).toISOString(), now)}, ` : ''
  return { words: `${at}once ${session.name} is quiet`, short: `${at}once quiet` }
}

/** How long ago the owner wrote, in whole words: "10 minutes ago", "just now". A clock a little ahead is no future. */
export function wroteAgo(at: string, now: number): string {
  const minutes = Math.floor((now - Date.parse(at)) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'} ago`
  return `at ${dayTime(at, now)}`
}

/** Its run waits only until the owner has not written there for a while: Run now lets that very run go. */
export const waitsForQuiet = ({ run }: Pick<Trigger, 'run'>) => run?.state === 'waiting' && run.reason === 'not_quiet'

/** A reminder (a single time, only a push) that no device took yet: the one kind of run that waits with a number. The hub
 *  tries it again for an hour from its first try, and Run now makes the next try at once. */
export const waitsForDevice = (run: TriggerRun | null | undefined) =>
  run?.state === 'waiting' && run.number != null && !!run.handed_at && run.session_id == null // a single time, only a push: one changed to go into a session meanwhile is none
const TRIES_MS = 3_600_000

/** What a trigger does next: its next time, or why there is none. `short`: beside its name in a row, where that says it in
 *  fewer words: the name goes first. `asks`: it waits for the owner. `session`: the one it goes into. */
export function nextSaid(t: Trigger, now: number, session?: Written): { words: string; short?: string; asks: boolean } {
  const quiet = (words: string) => ({ words, asks: false })
  if (t.plan?.ended) return quiet(endedText(t))
  if (t.approval.state === 'pending') return { words: 'waits for your approval', asks: true }
  if (t.approval.state === 'rejected') return quiet('rejected')
  if (isUnreadable(t)) return quiet('') // its line says so, and nothing about a time
  if (!t.enabled) return { words: heldBack(t)?.short ?? 'paused', asks: !!pausedItself(t) }
  if (waitsForDevice(t.run)) return quiet('no device yet')
  if (t.run) return { ...quiet(isGoing(t.run) ? 'running' : 'waiting'), ...(isGoing(t.run) ? null : onceQuiet(t.run, now, session)) }
  return quiet(t.plan?.next_at ? timeUntil(t.plan.next_at, now) : '')
}

const PAUSED_ITSELF = {
  failures: 'Paused after 3 failures', // the hub's rule: three in a row
  mode: 'Paused: its permission mode is gone',
} as const

/** Why it paused itself and waits for the owner; null: it did not. */
export const pausedItself = ({ needs_owner: why }: Pick<Trigger, 'needs_owner'>): string | null =>
  why === 'failures' || why === 'mode' ? PAUSED_ITSELF[why] : (heldBack({ needs_owner: why })?.whole ?? null)

/** The same beside its name in a row. */
export const pausedShort = (t: Pick<Trigger, 'needs_owner'>): string | null =>
  t.needs_owner === 'mode' ? 'Paused: mode is gone' : (heldBack(t)?.short ?? pausedItself(t))

/** It ran a lot without the owner, or they were away long, and it stopped for that. */
export const heldBack = ({ needs_owner: why }: Pick<Trigger, 'needs_owner'>) => (why === 'rounds' || why === 'away' ? HELD_BACK[why] : null)

/** The clock in a session's header. */
export interface ClockSaid {
  /** as short as a phone's title bar needs, at most 6 letters */
  words: string
  label: string
  /** it waits for the owner */
  asks: boolean
  /** of the trigger it speaks of */
  sign: SignKind
}

const SOON_MS = 12 * 3_600_000
/** A next time in one word: "4 min", "16:20" within half a day, "Mon" within the week, "31 Jan". */
function clockWord(at: number, now: number): string {
  const minutes = Math.round((at - now) / 60_000)
  if (minutes < 1) return 'now'
  if (minutes < 60) return `${minutes} min`
  if (at - now < SOON_MS) return clock(new Date(at))
  const days = daysFrom(now, at)
  if (days === 0) return clock(new Date(at))
  return (days < 7 ? WEEKDAY : DATE).format(at)
}

/** What a session's clock says of its triggers: a run that goes or waits, else the next time of its timers; where none
 *  will go off, that one paused itself. Null: nothing to say (or not for a moment). */
export function clockSaid(triggers: readonly Trigger[], now: number): ClockSaid | null {
  const active = triggers.filter((t) => t.plan && t.enabled && !t.plan.ended && t.approval.state !== 'rejected')
  const going = active.find((t) => t.run && isGoing(t.run))
  if (going) return { words: 'now', label: `Runs now: ${going.name}`, asks: false, sign: signOf(going) }
  const waiting = active.find((t) => t.run)
  if (waiting)
    return {
      words: 'waits',
      label: `Waits: ${[waiting.name, waitsFor(waiting.run!, now)].filter(Boolean).join(', ')}`,
      asks: false,
      sign: signOf(waiting),
    }
  const next = active.filter((t) => t.plan!.next_at).sort((a, b) => Date.parse(a.plan!.next_at!) - Date.parse(b.plan!.next_at!))[0]
  if (next) {
    const at = next.plan!.next_at!
    return { words: clockWord(Date.parse(at), now), label: `Next run ${timeUntil(at, now)}: ${next.name}`, asks: false, sign: signOf(next) }
  }
  // a timer that will go off, its next time not told yet; one by what sessions do never has one, and hides no pause
  if (active.some((t) => !t.plan!.events)) return null
  const paused = triggers.find((t) => pausedItself(t) && !t.plan?.ended)
  return paused ? { words: 'paused', label: `${pausedItself(paused)}: ${paused.name}`, asks: true, sign: signOf(paused) } : null
}

export type Result = NonNullable<TriggerRun['result']>

export const RESULT_WORDS: Record<Result, string> = {
  nothing_new: 'nothing new',
  finished: 'finished',
  failed: 'failed',
  skipped: 'skipped',
  not_known: 'not known',
}

/** What became of an outside event, by the marks a timer's runs have. */
const OUTCOME_RESULT: Record<FiringOutcome, [Result, string]> = {
  delivered: ['finished', 'delivered'],
  started: ['finished', 'started'],
  notified: ['finished', 'notified'],
  filtered: ['skipped', 'filtered'],
  deduped: ['skipped', 'duplicate'],
  paused: ['skipped', 'paused'],
  rate_limited: ['skipped', 'rate limited'],
  not_approved: ['skipped', 'not approved'],
  failed: ['failed', 'failed'],
}

/** When a run went in; one that never did, when it was for. */
const timeOfRun = (run: TriggerRun) => run.handed_at ?? run.planned_at
/** From when to when a run stands for: one, or several planned times skipped in a row. */
const spanOf = (run: TriggerRun) =>
  run.times > 1 ? { from: run.planned_at, to: run.ended_at ?? run.planned_at } : { from: timeOfRun(run), to: timeOfRun(run) }

/** How it went last, and when (an outside event's day alone, once it is over); null for one from outside that was never
 *  set off, or whose events wait for its approval. */
export function lastSaid(t: Trigger, now: number): { result: Result | null; words: string } | null {
  if (isUnreadable(t)) return null
  if (t.plan) {
    const last = t.last_run
    if (!last?.result) return { result: null, words: 'not run yet' }
    return { result: last.result, words: `${RESULT_WORDS[last.result]} ${dayTime(timeOfRun(last), now)}` }
  }
  if (!t.last_fired_at || !t.last_outcome || t.approval.state === 'pending') return null
  const [result, words] = OUTCOME_RESULT[t.last_outcome]
  return { result, words: `${words} ${dayOf(t.last_fired_at, now).trim() || dayTime(t.last_fired_at, now)}` }
}

type Reason = NonNullable<TriggerRun['reason']>
/** Why it waits now, and why it did not run then. */
const REASONS: Record<Reason, [now: string, then: string]> = {
  previous: ['the one before is still going', 'the one before was still going'],
  busy: ['the session is busy', 'the session was busy'],
  prompt: ['a prompt is open', 'a prompt was open'],
  draft: ['a draft is in the input box', 'a draft was in the input box'],
  limit: ['usage limit', 'usage limit'],
  offline: ['its machine is offline', 'its machine was offline'],
  hub_off: ['the hub was off', 'the hub was off'],
  paused: ['paused', 'it was paused'],
  ended: ['ended', 'it had ended'],
  no_session: ['no session for it', 'no session for it'],
  not_quiet: ['once the session is quiet', 'the session was not quiet'],
  sessions: ['three of its sessions are still open', 'three of its sessions were still open'],
}

/** Why a run that has not gone in waits; empty when nothing says. */
export function waitsFor(run: TriggerRun, now: number): string {
  if (waitsForDevice(run)) {
    const until = new Date(Date.parse(run.handed_at!) + TRIES_MS).toISOString()
    return `no device took it yet, tries again until ${dayTime(until, now)}`
  }
  return !isGoing(run) && run.reason ? REASONS[run.reason][0] : ''
}

/** One line of a trigger's history: a run, or several equal ones that had nothing to say. */
export interface HistoryLine {
  key: number
  result: Result | null
  /** it did not go off, as it would go round again */
  stopped: boolean
  words: string
  note: string
  time: string
  /** the session that run started or went into */
  sessionId: string | null
}

function noteOf(run: TriggerRun, now: number, any: boolean): string {
  if (run.state !== 'ended') return waitsFor(run, now)
  const parts: string[] = []
  if (run.by === 'now') parts.push('Run now')
  if (run.stopped) parts.push('would go round again')
  if (run.round) parts.push(`round ${run.round}`)
  if (run.told && (any || run.told.count > 1)) parts.push(toldText(run.told))
  if (run.late) parts.push(`ran late, planned ${dayTime(run.planned_at, now)}`)
  else if (run.reason === 'sessions' && run.detail)
    parts.push(`${REASONS.sessions[1]}: ${run.detail}`) // their names
  else if (run.reason) parts.push(REASONS[run.reason][1])
  if (run.fresh === 'failed') parts.push('no fresh start')
  if (run.detail && (run.late || run.reason !== 'sessions')) parts.push(run.detail)
  return parts.join(' · ')
}

/** Its runs (newest first) as lines: equal ones in a row that had nothing to say (nothing new, skipped for the same
 *  reason, in one session) fold into one with their number; every finding and every failure keeps its own. `any`: it goes
 *  by any session of a project, so each run says whose doing it was; else only one that tells of several does. */
export function historyLines(newestFirst: readonly TriggerRun[], now: number, any = false): HistoryLine[] {
  const lines: (HistoryLine & { fold: string | null; count: number; newest: string; oldest: string })[] = []
  for (const run of newestFirst) {
    const { from, to } = spanOf(run)
    const note = noteOf(run, now, any)
    const fold = run.result === 'nothing_new' || run.result === 'skipped' ? `${run.result} ${note} ${run.session_id ?? ''}` : null
    const last = lines.at(-1)
    if (fold && last?.fold === fold) {
      last.count += run.times
      last.oldest = from
      continue
    }
    const words = run.stopped ? 'stopped' : run.result ? RESULT_WORDS[run.result] : isGoing(run) ? 'running' : 'waiting'
    lines.push({
      key: run.id,
      result: run.result ?? null,
      stopped: !!run.stopped,
      words,
      note,
      time: '',
      sessionId: run.session_id ?? null,
      fold,
      count: run.times,
      newest: to,
      oldest: from,
    })
  }
  return lines.map(({ key, result, stopped, words, note, sessionId, count, newest, oldest }) => {
    const [from, to] = [dayTime(oldest, now), dayTime(newest, now)]
    return {
      key,
      result,
      stopped,
      note,
      sessionId,
      words: count > 1 ? `${words} ×${count}` : words,
      time: from === to ? to : `${from}–${to}`,
    }
  })
}
