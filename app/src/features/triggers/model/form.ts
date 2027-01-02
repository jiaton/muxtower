/** What the form holds: today's draft of a trigger from outside (`draft.ts`), and a timer's schedule as typed. */
import type { NewPlan, SessionEvents, Trigger, TriggerCheck, TriggerPatch, TriggerPlan, TriggerSpec } from '@/lib/api/types'
import { draftOf, EMPTY_DRAFT, lengthOf, MAX_PUSHED, patchOf, problems, specOf, timerAction, whole, type Draft } from './draft'
import { daysText, everyText, isUnreadable, whenText } from './timing'
import { NOTHING_WATCHED, picked, watchProblems, type Unseen, type Watched } from './watched'
import { here, isKnown, momentAt, readable, wallClock } from './zone'

type When = NonNullable<NewPlan['when']>
type Ends = TriggerPlan['ends']
export type Day = NonNullable<Extract<When, { kind: 'daily' }>['days']>[number]

export const WEEK: readonly Day[] = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']

export interface FormDraft extends Draft {
  when: 'once' | 'repeats' | 'session' | 'outside'
  /** a session: whose doing sets it off, and which */
  watched: Watched
  /** a session: it pauses and slows down where it runs a lot without the owner */
  holdBack: boolean
  /** once: the day, "2027-01-04" */
  day: string
  /** once, and on days: "09:00" */
  time: string
  every: string
  unit: 'seconds' | 'minutes' | 'hours' | 'days'
  days: Day[]
  /** `mixed`: several at once, as an agent can set them; kept as they are */
  ends: 'done' | 'count' | 'date' | 'never' | 'mixed'
  count: string
  lastDay: string
  tell: NewPlan['tell']
  /** its session starts fresh before each run; null: its hub knows no such thing, and is told nothing of it */
  fresh: TriggerPlan['fresh'] | null
  /** its name was typed; until then it follows the text, or the schedule */
  named: boolean
}

/** A new trigger's form: once, at the next full hour. */
export function newForm(now: number, zone: string, to = ''): FormDraft {
  const { day, time } = wallClock(now + 3_600_000, zone)
  return {
    ...EMPTY_DRAFT,
    to,
    when: 'once',
    watched: NOTHING_WATCHED,
    holdBack: true,
    day,
    time: `${time.slice(0, 2)}:00`,
    every: '10',
    unit: 'minutes',
    days: WEEK.slice(0, 5),
    ends: 'never',
    count: '50',
    lastDay: day,
    tell: 'always',
    fresh: 'off',
    named: false,
  }
}

function endsFields(ends: Ends): Partial<FormDraft> {
  const set = [ends.when_done, ends.runs, ends.on].filter(Boolean).length
  return {
    ends: set > 1 ? 'mixed' : ends.when_done ? 'done' : ends.runs ? 'count' : ends.on ? 'date' : 'never',
    ...(ends.runs ? { count: String(ends.runs) } : {}),
    ...(ends.on ? { lastDay: ends.on } : {}),
  }
}

function whenFields(when: When, zone: string): Partial<FormDraft> {
  if (when.kind === 'once') return { when: 'once', ...wallClock(Date.parse(when.at), zone) }
  if (when.kind === 'daily')
    return {
      when: 'repeats',
      unit: 'days',
      time: when.time,
      days: when.days?.length ? WEEK.filter((d) => when.days!.includes(d)) : [...WEEK],
    }
  const [unit, size] = when.seconds % 3600 === 0 ? (['hours', 3600] as const) : when.seconds % 60 === 0 ? (['minutes', 60] as const) : (['seconds', 1] as const) // prettier-ignore
  return { when: 'repeats', unit, every: String(when.seconds / size) }
}

const watchedOf = ({ sessions, project, on }: SessionEvents): Watched => ({
  sessions: project || !sessions?.length ? [''] : sessions,
  project: project ?? null,
  on,
})

/** What sets it off, as its hub takes it; null for one that goes by the clock, or from outside. */
export const eventsOf = ({ when, watched: w }: FormDraft): SessionEvents | null =>
  when !== 'session'
    ? null
    : w.project === null
      ? { sessions: picked(w), project: null, on: w.on }
      : { sessions: [], project: w.project, on: w.on }

/** A trigger's form as it stands. A schedule the hub cannot read begins as a new one's. */
export function formOf(t: Trigger, now: number): FormDraft {
  const zone = readable(t.plan?.zone)
  const base = { ...newForm(now, zone), ...draftOf(t), named: true }
  if (!t.plan) return { ...base, when: 'outside' }
  return {
    ...base,
    tell: t.plan.tell,
    fresh: t.plan.fresh ?? null,
    ...endsFields(t.plan.ends),
    holdBack: t.plan.hold_back ?? true,
    ...(t.plan.when ? whenFields(t.plan.when, zone) : t.plan.events ? { when: 'session', watched: watchedOf(t.plan.events) } : {}),
  }
}

/** The form as its hub can take it. `places`: its timers can do more than go into a session (`hasPlaces`). `fresh`: the
 *  session it goes into can start fresh. `mode`: what its new sessions run in where nothing is chosen. `keepsDone`: it
 *  ended when done before, and keeps that: else a push does not, as nobody says it is done. */
export function fitted(
  d: FormDraft,
  { places, fresh, mode, keepsDone = false }: { places: boolean; fresh: boolean; mode: string; keepsDone?: boolean },
): FormDraft {
  if (d.when === 'outside') return d
  if (!places) return { ...d, kind: 'deliver', fresh: null }
  return {
    ...d,
    fresh: d.kind === 'deliver' && fresh ? (d.fresh ?? 'off') : 'off',
    mode: d.mode || mode,
    ends: d.kind === 'notify' && d.ends === 'done' && !keepsDone ? 'never' : d.ends,
  }
}

const SECONDS = { seconds: 1, minutes: 60, hours: 3600 } as const

/** Its schedule; null for one without: from outside, or by what sessions do. Once: that wall-clock time in the plan's zone, for the hub to read by it; but
 *  where this browser has no clock for that `zone`, the form showed this device's, and the moment itself is sent. */
export function whenOf(d: FormDraft, zone?: string | null): When | null {
  if (d.when === 'outside' || d.when === 'session') return null
  if (d.when === 'once') {
    const shown = zone && !isKnown(zone) ? momentAt(d.day, d.time, readable(zone)) : null
    return { kind: 'once', at: shown === null ? `${d.day}T${d.time}:00` : new Date(shown).toISOString() }
  }
  if (d.unit !== 'days') return { kind: 'every', seconds: whole(d.every) * SECONDS[d.unit] }
  return { kind: 'daily', time: d.time, days: d.days.length === WEEK.length ? [] : WEEK.filter((day) => d.days.includes(day)) }
}

/** The time here of what is filled in, where the hub's clock is not the reader's, as its line will say it: "(08:00 here)",
 *  "(Tue-Sat 02:45 here)"; '' where there is none to say, as for a day that is past: a year half typed is one. */
export function timeHere(d: FormDraft, zone: string | null | undefined, now: number, reader = here()): string {
  if (!zone || d.when === 'outside' || d.when === 'session' || (d.when === 'repeats' && !d.days.length)) return ''
  const at = momentAt(d.day, d.time, zone)
  if (d.when === 'once' && (at === null || d.day < wallClock(now, zone).day)) return ''
  const when = d.when === 'once' ? { kind: 'once' as const, at: new Date(at!).toISOString() } : whenOf(d)!
  return /\(.+ here\)$/.exec(whenText(when, zone, now, null, reader))?.[0] ?? ''
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** The trigger a form was opened on, and the form as it was then: what was not touched is sent back as it came. */
export interface Opened {
  trigger: Trigger
  form: FormDraft
}

const untouchedWhen = (d: FormDraft, was?: Opened) => !!was?.trigger.plan?.when && same(whenOf(d), whenOf(was.form))

function endsOf(d: FormDraft, was?: Opened): Ends {
  const typed = (x: FormDraft) => [x.when === 'once', x.ends, x.ends === 'count' && x.count, x.ends === 'date' && x.lastDay]
  if (was?.trigger.plan && same(typed(d), typed(was.form))) return was.trigger.plan.ends
  if (d.when === 'once') return { when_done: false }
  if (d.ends === 'mixed') return was?.trigger.plan?.ends ?? { when_done: false }
  return {
    when_done: d.ends === 'done',
    ...(d.ends === 'count' ? { runs: whole(d.count) } : {}),
    ...(d.ends === 'date' ? { on: d.lastDay } : {}),
  }
}

/** Every plan goes out through here, with this browser's zone: where the hub knows none of the owner's, "weekdays
 *  09:00" would else be read by its computer's clock. */
export const sentPlan = (
  plan: Pick<NewPlan, 'when' | 'events' | 'ends' | 'tell' | 'fresh' | 'hold_back'>,
  browserZone: string | undefined = here(),
): NewPlan => ({
  when: plan.when ?? null,
  events: plan.events ?? null, // always said: left out, the hub takes this for a page that cannot show them
  ends: plan.ends,
  tell: plan.tell,
  ...(plan.fresh ? { fresh: plan.fresh } : {}), // left out, it stays as it is
  ...(plan.hold_back == null ? {} : { hold_back: plan.hold_back }),
  browser_zone: browserZone ?? null,
})

/** An ended timer's plan, sent again as it is, starts anew; null where that time is over (once, or its last day is
 *  past), or where a session it needs is gone: the owner picks another. */
export function planAgain({ plan }: Trigger, now: number): NewPlan | null {
  if (!plan || (!plan.when && !plan.events) || plan.when?.kind === 'once') return null
  if (plan.events && plan.ended?.why === 'archived') return null
  if (plan.ends.on && plan.ends.on < wallClock(now, readable(plan.zone)).day) return null // a day where its clock is
  return sentPlan({ when: plan.when, events: plan.events, ends: plan.ends, tell: plan.tell })
}

const planOf = (d: FormDraft, browserZone: string | undefined, zone: string | null | undefined, was?: Opened): NewPlan =>
  sentPlan(
    {
      when: untouchedWhen(d, was) ? was!.trigger.plan!.when! : whenOf(d, zone),
      events: eventsOf(d),
      // only what was switched: an agent's trigger is refused any word of it but on
      hold_back: d.when === 'session' && d.holdBack !== (was?.form.holdBack ?? true) ? d.holdBack : null,
      ends: endsOf(d, was),
      tell: d.tell,
      fresh: d.fresh,
    },
    browserZone,
  )

/** `browserZone`: always sent; the hub takes it only where it knows no `zone` of the owner's. */
export function newTrigger(d: FormDraft, browserZone: string | undefined, zone?: string | null): TriggerSpec {
  if (d.when === 'outside') return specOf(d)
  const { name, enabled } = specOf(d)
  return {
    name,
    enabled,
    action: timerAction(d),
    instruction: d.instruction.trim(),
    filter: [],
    rate_per_hour: null,
    plan: planOf(d, browserZone, zone),
  }
}

/** What the hub is asked of a trigger by what sessions do before it is saved; null while something is missing. */
export function checkOf(d: FormDraft, id?: string): TriggerCheck | null {
  const events = eventsOf(d)
  if (!events || Object.keys(watchProblems(d.watched)).length || (d.kind === 'deliver' && !d.to.trim())) return null
  return { id: id ?? null, action: timerAction(d), events }
}

/** A changed trigger. One that had ended, or whose schedule could not be read, runs again with what it is given. */
export function changed(d: FormDraft, was: Opened, browserZone: string | undefined): TriggerPatch {
  if (d.when === 'outside') return patchOf(d)
  const { name } = patchOf(d)
  const { plan } = was.trigger
  return {
    name, action: timerAction(d), instruction: d.instruction.trim(), plan: planOf(d, browserZone, plan?.zone, was), clear_dedupe: false, clear_rate: false,
    ...(plan?.ended || isUnreadable(was.trigger) ? { enabled: true } : {}),
  } // prettier-ignore
}

export type FormProblems = ReturnType<typeof problems> & Partial<Record<'when' | 'days' | 'count' | 'lastDay' | 'watched' | 'on', string>>

const YEAR = 366 * 86_400

/** What is wrong with it, said for the field it is about. `zone`: whose clock its times are by. `unseen`: the sessions
 *  it names that are not there to pick (`unseenOf`): a gone one is no mistake beside another; if all are, it does not start. */
export function formProblems(d: FormDraft, now: number, zone: string, was?: Opened, unseen?: ReadonlyMap<string, Unseen>): FormProblems {
  const found = problems(d)
  const out: FormProblems = d.when === 'outside' ? found : { name: found.name, to: found.to, instruction: found.instruction }
  if (found.to) out.to = 'Choose a session.'
  if (d.when !== 'outside') {
    if (!d.instruction.trim()) out.instruction = d.kind === 'notify' ? 'Say what the push says.' : 'Say what the agent should do.'
    else if (d.kind === 'notify' && lengthOf(d.instruction) > MAX_PUSHED) out.instruction = `A push shows at most ${MAX_PUSHED} characters.`
    const today = wallClock(now, zone)
    // A time left as it was is no mistake, unless the timer is over: then it needs another.
    const keeps = untouchedWhen(d, was) && !was!.trigger.plan!.ended
    if (d.when === 'once') {
      if (!d.day || !d.time) out.when = 'Pick a day and a time.'
      else if (!keeps && `${d.day} ${d.time}` <= `${today.day} ${today.time}`) out.when = 'This time is past.'
    } else {
      if (d.when === 'session') {
        Object.assign(out, watchProblems(d.watched))
        const named = d.watched.project === null ? picked(d.watched) : []
        if (named.length && named.every((id) => unseen?.get(id)?.gone) && (!was || was.trigger.plan?.ended))
          out.watched = 'Choose a session that is there.'
        if (d.kind === 'deliver' && d.watched.project === null && picked(d.watched).includes(d.to.trim()))
          out.watched = 'It cannot wait for the session it goes to.'
      } else if (d.unit === 'days') {
        if (!d.time) out.when = 'Pick a time.'
        if (!d.days.length) out.days = 'Pick a day.'
      } else {
        const seconds = whole(d.every) * SECONDS[d.unit]
        if (!(seconds >= 1 && seconds <= YEAR)) out.when = 'A whole number, 1 or more, and at most a year.'
      }
      if (d.ends === 'count' && !(whole(d.count) >= 1 && whole(d.count) <= 1_000_000)) out.count = 'A whole number, 1 or more.'
      if (d.ends === 'date') {
        const kept = !!was?.trigger.plan && !was.trigger.plan.ended && was.trigger.plan.ends.on === d.lastDay
        if (!d.lastDay) out.lastDay = 'Pick a day.'
        else if (!kept && d.lastDay < today.day) out.lastDay = 'This day is past.'
      }
    }
  }
  return Object.fromEntries(Object.entries(out).filter(([, text]) => text))
}

const wordsOf = (text: string) => text.normalize('NFKD').replace(/[\u0300-\u036f'’]/g, '').toLowerCase().match(/[a-z0-9]+/g) ?? [] // prettier-ignore

/** When it goes off, in a name's words: "once 1620", "every 10 min", "daily 0900", "weekdays 0900", "from outside". What is
 *  not filled in yet is left out. */
function scheduleWords(d: FormDraft): string {
  if (d.when === 'outside') return 'from outside'
  if (d.when === 'session') return 'when a session is done'
  const time = d.time.replace(':', '')
  if (d.when === 'once') return `once ${time}`
  if (d.unit === 'days') return `${d.days.length === WEEK.length ? 'daily' : d.days.length ? daysText(d.days) : 'days'} ${time}`
  return whole(d.every) >= 1 ? everyText(whole(d.every) * SECONDS[d.unit]) : 'repeats'
}

/** A name for what has none typed, as `muxtower trigger` takes it: the text's first words, or, of a text without a Latin
 *  letter or digit (Chinese), its schedule; never one that is there already. */
export function nameFrom(d: FormDraft, taken: readonly string[]): string {
  if (!d.instruction.trim()) return ''
  const base = wordsOf(d.instruction).slice(0, 3).join('-').slice(0, 40).replace(/-$/, '') || wordsOf(scheduleWords(d)).join('-')
  let name = base
  for (let n = 2; taken.includes(name); n++) name = `${base}-${n}`
  return name
}
