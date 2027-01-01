/** The demo's clock for triggers: when a timer goes off next, and the runs it had. Nothing really runs: a time that
 *  comes while the demo is open is written down as a run that found nothing new. */
import type { NewPlan, Trigger, TriggerPlan, TriggerRun } from '@/lib/api/types'

const DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'] as const
export const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone

/** The first time of `when` after `now`; `from`: where an "every" grid starts. */
export function nextTime(when: NewPlan['when'], now: number, from = now): number | null {
  if (when.kind === 'once') return Date.parse(when.at) > now ? Date.parse(when.at) : null
  if (when.kind === 'every') {
    const step = when.seconds * 1000
    return from + (Math.floor((now - from) / step) + 1) * step
  }
  const [hour, minute] = when.time.split(':').map(Number) as [number, number]
  for (let day = 0; day <= 7; day++) {
    const at = new Date(now)
    at.setDate(at.getDate() + day)
    at.setHours(hour, minute, 0, 0)
    if (at.getTime() > now && (!when.days?.length || when.days.includes(DAYS[at.getDay()]!))) return at.getTime()
  }
  return null
}

/** A plan as the hub keeps it. With the same `when` as `old`, a running one keeps its next time and its count. */
export function planned(plan: NewPlan, old?: TriggerPlan | null): TriggerPlan {
  const same = old && !old.ended && JSON.stringify(old.when) === JSON.stringify(plan.when)
  const next = same ? old.next_at : nextTime(plan.when, Date.now())
  return {
    when: plan.when,
    zone: old?.zone ?? ZONE,
    ends: plan.ends ?? { when_done: false },
    tell: plan.tell,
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
