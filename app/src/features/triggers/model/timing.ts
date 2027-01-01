/** A trigger's times and results in a few words: when it goes off, its next time, its last run, its history. Every
 *  place that names them (the page, a session's sheet, the conversation) says them from here. */
import type { FiringOutcome, Trigger, TriggerPlan, TriggerRun } from '@/lib/api/types'
import { clock } from '@/lib/time'

type When = NonNullable<TriggerPlan['when']>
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
function dayOf(iso: string, now: number): string {
  const at = Date.parse(iso)
  const days = daysFrom(now, at)
  const day =
    days === 0
      ? ''
      : days === 1
        ? 'tomorrow '
        : days === -1
          ? 'yesterday '
          : Math.abs(days) < 7
            ? `${WEEKDAY.format(at)} `
            : `${DATE.format(at)} `
  return day
}

/** The next time: how long until then while it is near ("in 4 min", "in 1 h 40 min"), else when ("17:20"). */
export function timeUntil(iso: string, now: number): string {
  const minutes = Math.round((Date.parse(iso) - now) / 60_000)
  if (minutes < 1) return 'now'
  if (minutes < 60) return `in ${minutes} min`
  if (minutes < 180) return `in ${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`
  return dayTime(iso, now)
}

/** What `zone`'s clock is ahead of UTC at `at`, in minutes; null for a zone this browser does not know. */
function offsetOf(zone: string, at: number): number | null {
  try {
    const parts = new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' }).formatToParts(at)
    const m = /([+-])(\d\d):(\d\d)/.exec(parts.find((p) => p.type === 'timeZoneName')?.value ?? '')
    return m ? (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 0
  } catch {
    return null
  }
}

const HALF_A_YEAR = 182 * 86_400_000
const sameClocks = new Map<string, boolean>()
/** Whether two zones' clocks say the same, now and half a year on (so summer time counts). */
function sameClock(a: string, b: string, now: number): boolean {
  if (a === b) return true
  const key = `${a} ${b}`
  let same = sameClocks.get(key)
  if (same === undefined) {
    same = [now, now + HALF_A_YEAR].every((at) => offsetOf(a, at) !== null && offsetOf(a, at) === offsetOf(b, at))
    sameClocks.set(key, same)
  }
  return same
}

/** The reader's own zone. */
export const here = () => Intl.DateTimeFormat().resolvedOptions().timeZone
/** "Europe/Berlin" as "Berlin". */
const cityOf = (zone: string) => zone.split('/').at(-1)!.replaceAll('_', ' ')

/** The city a form names beside its times: only where that zone's clock is not the reader's. */
export const zoneNote = (zone: string | null | undefined, now: number, reader = here()) =>
  zone && !sameClock(zone, reader, now) ? cityOf(zone) : null

export const DAY_NAMES = { mon: 'Mon', tue: 'Tue', wed: 'Wed', thu: 'Thu', fri: 'Fri', sat: 'Sat', sun: 'Sun' } as const
const WEEK = Object.keys(DAY_NAMES) as (keyof typeof DAY_NAMES)[]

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

/** When it goes off: "once, 16:20", "every 10 min", "weekdays 09:00"; a clock time's zone named only where that zone's
 *  clock is not the reader's. */
export function whenText(when: When, zone: string, now: number, reader = here()): string {
  switch (when.kind) {
    case 'once':
      return `once, ${dayTime(when.at, now)}` // a moment: said in the reader's own time
    case 'every':
      return everyText(when.seconds)
    case 'daily':
      return `${daysText(when.days)} ${when.time}${sameClock(zone, reader, now) ? '' : `, ${cityOf(zone)}`}`
  }
}

/** When a trigger goes off, as its line says it: a timer's schedule, or that it waits for events from outside. A
 *  schedule the hub cannot read (a newer muxtower wrote it, or its zone is unknown there) is said as that. */
export function scheduleText({ plan }: Pick<Trigger, 'plan'>, now: number): string {
  if (!plan) return 'from outside'
  return plan.when ? whenText(plan.when, plan.zone, now) : UNREADABLE
}
const UNREADABLE = "This muxtower can't read its schedule"

/** A timer whose schedule the hub cannot read: it does not run until it is given another. */
export const isUnreadable = (t: Pick<Trigger, 'plan'>) => !!t.plan && !t.plan.when

/** How often it goes off in a day; 0 for one that does so once. */
export function runsADay(when: When): number {
  if (when.kind === 'every') return Math.round(86_400 / when.seconds)
  return when.kind === 'daily' ? 1 : 0
}

const runs = (n: number) => `${n} run${n === 1 ? '' : 's'}`

/** When a repeating one stops: "until done", "50 runs", "until 31 Jan"; empty for never. */
export function endsText(ends: Ends): string {
  const parts: string[] = []
  if (ends.when_done) parts.push('until done')
  if (ends.runs) parts.push(runs(ends.runs))
  if (ends.on) parts.push(`until ${DATE.format(new Date(`${ends.on}T12:00`))}`) // a day, no moment: noon is in it
  return parts.join(', ')
}

function endedText(plan: TriggerPlan): string {
  const { at, why } = plan.ended!
  switch (why) {
    case 'runs':
      return `ended, ${runs(plan.runs)}`
    case 'date':
      return `ended ${DATE.format(Date.parse(at))}`
    case 'archived':
      return 'ended, session archived'
    case 'once':
    case 'done':
      return 'done'
  }
}

/** A run's text is in its session and the agent is on it. */
const isGoing = (run: TriggerRun) => run.state === 'typing' || run.state === 'going'

/** What stands at a trigger's name: its next time, or why there is none. `asks`: it waits for the owner. */
export function nextSaid(t: Trigger, now: number): { words: string; asks: boolean } {
  const quiet = (words: string) => ({ words, asks: false })
  if (t.plan?.ended) return quiet(endedText(t.plan))
  if (t.approval.state === 'pending') return { words: 'waits for your approval', asks: true }
  if (t.approval.state === 'rejected') return quiet('rejected')
  if (isUnreadable(t)) return quiet('') // its line says so, and nothing about a time
  if (!t.enabled) return { words: 'paused', asks: t.needs_owner === 'failures' }
  if (t.run) return quiet(isGoing(t.run) ? 'running' : 'waiting')
  return quiet(t.plan?.next_at ? timeUntil(t.plan.next_at, now) : '')
}

/** Its last runs failed: the hub's rule is three in a row. */
export const PAUSED_BY_FAILURES = 'Paused after 3 failures'

/** The clock in a session's header. */
export interface ClockSaid {
  /** as short as a phone's title bar needs, at most 6 letters */
  words: string
  label: string
  /** it waits for the owner */
  asks: boolean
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
  if (going) return { words: 'now', label: `Runs now: ${going.name}`, asks: false }
  const waiting = active.find((t) => t.run)
  if (waiting) return { words: 'waits', label: `Waits: ${[waiting.name, waitsFor(waiting.run!)].filter(Boolean).join(', ')}`, asks: false }
  const next = active.filter((t) => t.plan!.next_at).sort((a, b) => Date.parse(a.plan!.next_at!) - Date.parse(b.plan!.next_at!))[0]
  if (next) {
    const at = next.plan!.next_at!
    return { words: clockWord(Date.parse(at), now), label: `Next run ${timeUntil(at, now)}: ${next.name}`, asks: false }
  }
  if (active.length) return null
  const failed = triggers.find((t) => t.needs_owner === 'failures' && !t.plan?.ended)
  return failed ? { words: 'paused', label: `${PAUSED_BY_FAILURES}: ${failed.name}`, asks: true } : null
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
}

/** Why a run that has not gone in waits; empty when nothing says. */
export const waitsFor = (run: TriggerRun) => (!isGoing(run) && run.reason ? REASONS[run.reason][0] : '')

/** One line of a trigger's history: a run, or several equal ones that had nothing to say. */
export interface HistoryLine {
  key: number
  result: Result | null
  words: string
  note: string
  time: string
}

function noteOf(run: TriggerRun, now: number): string {
  if (run.state !== 'ended') return waitsFor(run)
  const parts: string[] = []
  if (run.by === 'now') parts.push('Run now')
  if (run.late) parts.push(`ran late, planned ${dayTime(run.planned_at, now)}`)
  else if (run.reason) parts.push(REASONS[run.reason][1])
  if (run.detail) parts.push(run.detail)
  return parts.join(' · ')
}

/** Its runs (newest first) as lines: equal ones in a row that had nothing to say (nothing new, skipped for the same
 *  reason) fold into one with their number; every finding and every failure keeps its own. */
export function historyLines(newestFirst: readonly TriggerRun[], now: number): HistoryLine[] {
  const lines: (HistoryLine & { fold: string | null; count: number; newest: string; oldest: string })[] = []
  for (const run of newestFirst) {
    const { from, to } = spanOf(run)
    const note = noteOf(run, now)
    const fold = run.result === 'nothing_new' || run.result === 'skipped' ? `${run.result} ${note}` : null
    const last = lines.at(-1)
    if (fold && last?.fold === fold) {
      last.count += run.times
      last.oldest = from
      continue
    }
    const words = run.result ? RESULT_WORDS[run.result] : isGoing(run) ? 'running' : 'waiting'
    lines.push({ key: run.id, result: run.result ?? null, words, note, time: '', fold, count: run.times, newest: to, oldest: from })
  }
  return lines.map(({ key, result, words, note, count, newest, oldest }) => {
    const [from, to] = [dayTime(oldest, now), dayTime(newest, now)]
    return { key, result, note, words: count > 1 ? `${words} ×${count}` : words, time: from === to ? to : `${from}–${to}` }
  })
}
