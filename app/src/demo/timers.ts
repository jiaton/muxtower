/** The demo's clock for triggers: when a timer goes off next, and the runs it had. Nothing really runs: a time that
 *  comes while the demo is open is written down as a run that found nothing new. */
import type { NewPlan, Trigger, TriggerPlan, TriggerRun } from '@/lib/api/types'

type When = NonNullable<NewPlan['when']>

const DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'] as const
/** The hub's zone: this browser's, or another's for a look at the two apart (`?zone=America/Los_Angeles`). */
export const ZONE =
  (typeof location === 'undefined' ? null : new URLSearchParams(location.search).get('zone')) ??
  Intl.DateTimeFormat().resolvedOptions().timeZone

const WALL = new Intl.DateTimeFormat('en-CA', {
  timeZone: ZONE, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
}) // prettier-ignore
/** What the hub's clock says at `at`, read as if it were UTC's. */
function wall(at: number): number {
  const of = Object.fromEntries(WALL.formatToParts(at).map((p) => [p.type, Number(p.value)])) as Record<string, number>
  return Date.UTC(of.year!, of.month! - 1, of.day, of.hour, of.minute, of.second)
}
/** The moment the hub's clock says `said` (read as UTC's). Twice: the first guess may lie across a clock change. */
function moment(said: number): number {
  const guess = said + (said - wall(said))
  return guess + (said - wall(guess))
}

/** The first time of `when` after `now`; `from`: where an "every" grid starts. */
export function nextTime(when: When, now: number, from = now): number | null {
  if (when.kind === 'once') return Date.parse(when.at) > now ? Date.parse(when.at) : null
  if (when.kind === 'every') {
    const step = when.seconds * 1000
    return from + (Math.floor((now - from) / step) + 1) * step
  }
  const [hour, minute] = when.time.split(':').map(Number) as [number, number]
  for (let day = 0; day <= 7; day++) {
    const said = new Date(wall(now))
    said.setUTCDate(said.getUTCDate() + day)
    said.setUTCHours(hour, minute, 0, 0)
    const at = moment(said.getTime())
    if (at > now && (!when.days?.length || when.days.includes(DAYS[said.getUTCDay()]!))) return at
  }
  return null
}

/** The weekly time that came at `at`, by the hub's clock. */
export function weeklyAt(at: number): When {
  const said = new Date(wall(at))
  return { kind: 'daily', time: said.toISOString().slice(11, 16), days: [DAYS[said.getUTCDay()]!] }
}

/** "2027-01-04T09:00:00", with no zone of its own, is by the hub's clock; kept as the moment it is. */
const placed = (when: When): When =>
  when.kind === 'once' && !/(Z|[+-]\d\d:\d\d)$/.test(when.at)
    ? { ...when, at: new Date(moment(Date.parse(`${when.at}Z`))).toISOString() }
    : when

/** A plan as the hub keeps it. With the same `when` as `old`, a running one keeps its next time and its count. */
export function planned(plan: NewPlan, old?: TriggerPlan | null): TriggerPlan {
  const when = plan.when ? placed(plan.when) : null
  const events = plan.events ?? null
  const same = old && !old.ended && JSON.stringify([old.when, old.events ?? null]) === JSON.stringify([when, events])
  const next = same ? old.next_at : when && nextTime(when, Date.now())
  return {
    when,
    events,
    zone: old?.zone ?? ZONE,
    ends: plan.ends ?? { when_done: false },
    tell: plan.tell,
    fresh: plan.fresh ?? old?.fresh ?? 'off',
    hold_back: plan.hold_back ?? old?.hold_back ?? true,
    next_at: typeof next === 'number' ? new Date(next).toISOString() : (next ?? null),
    runs: same ? old.runs : 0,
    ended: null,
  }
}

/** The runs of every timer of one visit, newest first. */
export class Runs {
  private runs: TriggerRun[] = []
  private next = 1
  private readonly numbers = new Map<string, number>()

  add(t: Trigger, at: number, more: Partial<TriggerRun> = {}): TriggerRun {
    const iso = new Date(at).toISOString()
    const skipped = more.result === 'skipped'
    const number = skipped ? null : (this.numbers.get(t.name) ?? 0) + 1
    if (number) this.numbers.set(t.name, number)
    const run: TriggerRun = {
      id: this.next++, trigger_id: t.id, name: t.name, number, by: 'plan', planned_at: iso, session_id: t.session_id ?? null,
      state: 'ended', result: 'nothing_new', handed_at: skipped ? null : iso, ended_at: iso, late: false, reason: null, times: 1, detail: null, ...more,
    } // prettier-ignore
    this.runs.unshift(run)
    if (!skipped) t.last_run = run
    if (t.plan && !skipped && run.by === 'plan') t.plan.runs++
    return run
  }

  /** How far its numbers are before the runs kept here (older ones are gone, the count goes on). */
  startAt = (name: string, number: number) => void this.numbers.set(name, number)

  page(of: (run: TriggerRun) => boolean, limit: number, before: number | null): TriggerRun[] {
    return this.runs.filter((r) => of(r) && (before === null || r.id < before)).slice(0, limit)
  }

  /** What came due since it was last looked at. */
  catchUp(t: Trigger, now = Date.now()) {
    const plan = t.plan
    if (!plan?.next_at || !plan.when || plan.ended || !t.enabled) return
    const due = Date.parse(plan.next_at)
    if (due > now) return
    if (plan.when.kind === 'once') {
      this.add(t, due, { result: 'finished' })
      Object.assign(plan, { next_at: null, ended: { at: new Date(due).toISOString(), why: 'once' } })
      return
    }
    this.add(t, due)
    plan.next_at = new Date(nextTime(plan.when, now, due)!).toISOString()
  }
}
