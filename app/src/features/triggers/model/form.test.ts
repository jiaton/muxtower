import { describe, expect, it } from 'vitest'
import type { Trigger } from '@/lib/api/types'
import { at, NOW, outside, plan, timer } from '../test/timers'
import {
  changed,
  fitted,
  formOf,
  formProblems,
  nameFrom,
  newForm,
  newTrigger,
  planAgain,
  timeHere,
  type FormDraft,
  type Opened,
} from './form'
import { lengthOf } from './draft'
import { NAME_PATTERN } from './summary'
import { here, wallClock } from './zone'

const now = NOW.getTime()
const zone = here()
const opened = (trigger: Trigger): Opened => ({ trigger, form: formOf(trigger, now) })
const WRITTEN = { instruction: 'Look at CI.', to: 'builder', name: 'check-ci', named: true }
const form = (more: Partial<FormDraft> = {}): FormDraft => ({ ...newForm(now, zone), ...WRITTEN, ...more })

describe('a timer opened and saved unchanged is the same', () => {
  it.each([
    ['every 10 min', { when: { kind: 'every', seconds: 600 } }],
    ['every 2 h', { when: { kind: 'every', seconds: 7200 } }],
    ['every 90 s', { when: { kind: 'every', seconds: 90 } }],
    ['every day', { when: { kind: 'daily', time: '02:00', days: [] } }],
    ['days out of order', { when: { kind: 'daily', time: '09:00', days: ['fri', 'mon'] } }],
    ['once', { when: { kind: 'once', at: at(9, 0, 31).toISOString() } }],
    ['several ends at once', { ends: { when_done: true, runs: 50, on: '2027-01-31' } }],
    ['ends after runs', { ends: { when_done: false, runs: 3 } }],
    ['ends on a day', { ends: { when_done: false, on: '2027-01-31' } }],
    ['tells only on need', { tell: 'needs' }],
    ['a fresh start first', { fresh: 'quiet' }],
  ] as [string, Parameters<typeof plan>[0]][])('%s', (_, more) => {
    const t = timer('check-ci', { instruction: 'Look at CI.', plan: plan(more) })
    const was = opened(t)
    expect(formProblems(was.form, now, zone, was)).toEqual({})
    const { when, ends, tell, fresh } = t.plan!
    expect(changed(was.form, was, zone)).toEqual({
      name: 'check-ci',
      action: t.action,
      instruction: 'Look at CI.',
      plan: { when, events: null, ends, tell, fresh, browser_zone: zone },
      clear_dedupe: false,
      clear_rate: false,
    })
  })
})

it('one from outside with everything it can have, opened and saved unchanged, is the same', () => {
  const t = outside('deals', {
    action: {
      kind: 'start',
      cwd: '/srv',
      machine: 'laptop',
      role: 'triage',
      project: 'acme/app',
      message: 'm {payload}',
      runtime: 'codex',
    },
    instruction: 'Read it.',
    filter: [{ field: 'a.b', op: 'regex', value: '^x' }],
    dedupe: { days: 3, field: 'id' },
    rate_per_hour: 5,
  })
  const was = opened(t)
  expect(changed(was.form, was, zone)).toEqual({
    name: t.name, action: t.action, instruction: t.instruction, filter: t.filter, dedupe: t.dedupe, clear_dedupe: false, rate_per_hour: 5, clear_rate: false,
  }) // prettier-ignore
})

describe('what is sent', () => {
  it('a new timer of a hub that has them only for a session: its time without an offset, nothing that is only for events, and this browser’s zone', () => {
    const d = fitted(form({ kind: 'notify', fresh: 'quiet', day: '2026-12-31', time: '16:20', dedupe: true, filter: [{ field: 'a', op: 'equals', value: 'b' }] }), { places: false, fresh: true, mode: 'auto' }) // prettier-ignore
    expect(newTrigger(d, 'Europe/Berlin')).toEqual({
      name: 'check-ci', enabled: true, action: { kind: 'deliver', to: 'builder' }, instruction: 'Look at CI.', filter: [], rate_per_hour: null,
      plan: { when: { kind: 'once', at: '2026-12-31T16:20:00' }, events: null, ends: { when_done: false }, tell: 'always', browser_zone: 'Europe/Berlin' },
    }) // prettier-ignore
  })

  it('repeating ones, and their ends', () => {
    const of = (more: Partial<FormDraft>) => newTrigger(form({ when: 'repeats', ...more }), zone).plan
    expect(of({ every: '2', unit: 'hours', ends: 'done' })).toMatchObject({ when: { kind: 'every', seconds: 7200 }, ends: { when_done: true } }) // prettier-ignore
    expect(of({ unit: 'days', time: '09:00', days: ['wed', 'mon'], ends: 'count', count: '5' })).toMatchObject({
      when: { kind: 'daily', time: '09:00', days: ['mon', 'wed'] },
      ends: { when_done: false, runs: 5 },
    })
    expect(of({ ends: 'date', lastDay: '2027-01-31' })?.ends).toEqual({ when_done: false, on: '2027-01-31' })
  })

  it('an ended one, and one whose schedule could not be read, runs again; a paused one stays paused', () => {
    const ended = opened(timer('a', { plan: plan({ ended: { at: at(9).toISOString(), why: 'done' } }) }))
    expect(changed(ended.form, ended, zone).enabled).toBe(true)
    const unread = opened(timer('a', { enabled: false, plan: plan({ when: null, next_at: null }) }))
    expect(changed(unread.form, unread, zone)).toMatchObject({ enabled: true, plan: { when: { kind: 'once' } } })
    const paused = opened(timer('a', { enabled: false, paused_by: 'owner' }))
    expect(changed(paused.form, paused, zone)).not.toHaveProperty('enabled')
  })

  it('started again as it is, with this browser’s zone too', () => {
    const daily = { kind: 'daily', time: '09:00', days: [] } as const
    const ended = { at: at(9).toISOString(), why: 'done' } as const
    const t = timer('a', { plan: plan({ when: { ...daily, days: [] }, ended }) })
    expect(planAgain(t, now)).toEqual({ when: daily, events: null, ends: { when_done: false }, tell: 'always', browser_zone: zone })
    expect(planAgain(timer('a', { plan: plan({ when: { kind: 'once', at: at(9).toISOString() }, ended }) }), now)).toBeNull()
    expect(planAgain(timer('a', { plan: plan({ ends: { when_done: false, on: '2026-12-29' }, ended }) }), now)).toBeNull()
  })

  it('its last day is over by the clock of its zone, not by this device’s', () => {
    const until = (zone: string) => planAgain(timer('a', { plan: plan({ zone, ends: { when_done: false, on: '2027-01-04' }, ended: { at: at(9).toISOString(), why: 'date' } }) }), Date.parse('2027-01-05T07:30:00Z')) // prettier-ignore
    expect(until('America/Los_Angeles')).not.toBeNull() // Monday 23:30
    expect(until('America/New_York')).toBeNull() // Tuesday 02:30
  })
})

describe('where a timer goes, on a hub that has more than a session', () => {
  const HUB = { places: true, fresh: true, mode: 'auto' }
  const sent = (more: Partial<FormDraft>, hub = HUB) => newTrigger(fitted(form(more), hub), zone)

  it('a fresh start first, only into a session that can', () => {
    expect(sent({ fresh: 'quiet' }).plan).toMatchObject({ fresh: 'quiet' })
    expect(sent({ fresh: 'always' }, { ...HUB, fresh: false }).plan).toMatchObject({ fresh: 'off' })
  })

  it('a new session: its text is the instruction, with no message, in the mode the form showed', () => {
    const start = { kind: 'start', cwd: '~/code/shop', role: 'reviewer', fresh: 'quiet' } as const
    const { action, instruction, plan: sentPlan } = sent(start)
    expect(action).toEqual({
      kind: 'start', machine: null, cwd: '~/code/shop', role: 'reviewer', project: null, runtime: 'claude-code', permission_mode: 'auto',
    }) // prettier-ignore
    expect(instruction).toBe('Look at CI.')
    expect(sentPlan).toMatchObject({ fresh: 'off' })
    expect(sent({ ...start, mode: 'plan' }).action).toMatchObject({ permission_mode: 'plan' })
  })

  it('only a push: what it says is the instruction, and must be there', () => {
    const push = { kind: 'notify', to: '', instruction: 'Time to stretch.' } as const
    expect(sent(push)).toMatchObject({ action: { kind: 'notify' }, instruction: 'Time to stretch.' })
    expect(formProblems(form({ ...push, day: '2026-12-31' }), now, zone)).toEqual({})
    expect(formProblems(form({ ...push, day: '2026-12-31', instruction: ' ' }), now, zone)).toEqual({
      instruction: 'Say what the push says.',
    })
    const long = (length: number) => formProblems(form({ ...push, day: '2026-12-31', instruction: '🔔'.repeat(length) }), now, zone)
    expect(long(300)).toEqual({})
    expect(lengthOf('👨‍👩‍👧')).toBe(5) // as the hub counts and cuts: by code point, so a joined emoji is several
    expect(long(301)).toEqual({ instruction: 'A push shows at most 300 characters.' })
  })

  it('a push does not end when done; one that did keeps that in a change', () => {
    const push = { kind: 'notify', to: '', when: 'repeats', ends: 'done' } as const
    expect(sent(push).plan?.ends).toEqual({ when_done: false })
    const was = opened(timer('a', { action: { kind: 'notify' }, instruction: 'Time.', plan: plan({ ends: { when_done: true } }) }))
    expect(changed(fitted(was.form, { ...HUB, keepsDone: true }), was, zone).plan?.ends).toEqual({ when_done: true })
  })

  it('a changed one keeps the mode the hub told, also when the default is another by now', () => {
    const action = { kind: 'start', message: '', runtime: 'claude-code', permission_mode: 'plan' } as const
    const was = opened(timer('a', { action, instruction: 'Look at CI.', session_id: null }))
    expect(changed(fitted(was.form, HUB), was, zone).action).toMatchObject({ kind: 'start', permission_mode: 'plan' })
    expect(formProblems(was.form, now, zone, was)).toEqual({})
  })

  it('a hub that says nothing of a fresh start is told nothing of it', () => {
    const t = timer('a', { instruction: 'Look at CI.' })
    delete (t.plan as { fresh?: string }).fresh
    const was = opened(t)
    expect(changed(was.form, was, zone).plan).not.toHaveProperty('fresh')
  })

  it('one from outside is left as it is', () => {
    const d = form({ when: 'outside', kind: 'start' })
    expect(fitted(d, { places: false, fresh: false, mode: 'auto' })).toBe(d)
    expect(newTrigger(d, zone).action).toMatchObject({ message: 'Something came in:\n\n{payload}' })
    expect(newTrigger(d, zone).action).not.toHaveProperty('permission_mode')
  })
})

describe('a zone this browser does not know', () => {
  const there = (more: Parameters<typeof plan>[0]) =>
    timer('a', { instruction: 'Look at CI.', plan: plan({ zone: 'Not/AZone', next_at: null, ...more }) })

  it('an ended one with a last day: again, or over, by this browser’s day', () => {
    const ended = { at: at(9).toISOString(), why: 'done' } as const
    expect(planAgain(there({ ended, ends: { when_done: false, on: '2026-12-30' } }), now)).not.toBeNull()
    expect(planAgain(there({ ended, ends: { when_done: false, on: '2026-12-29' } }), now)).toBeNull()
  })

  it('once, opened and saved unchanged: it goes back as it came', () => {
    const t = there({ when: { kind: 'once', at: at(16, 20).toISOString() } })
    const was = opened(t)
    expect(was.form).toMatchObject({ day: '2026-12-30', time: '16:20' })
    expect(formProblems(was.form, now, zone, was)).toEqual({})
    expect(changed(was.form, was, zone).plan?.when).toEqual(t.plan!.when)
  })

  it('once, another time: the moment that was shown is sent, and what is past goes by the same clock', () => {
    const was = opened(there({ when: { kind: 'once', at: at(16, 20).toISOString() } }))
    expect(changed({ ...was.form, time: '17:45' }, was, zone).plan?.when).toEqual({ kind: 'once', at: at(17, 45).toISOString() })
    expect(formProblems({ ...was.form, time: '14:19' }, now, zone, was)).toEqual({ when: 'This time is past.' })
    expect(formProblems({ ...was.form, time: '14:21' }, now, zone, was)).toEqual({})
    const made = newTrigger(form({ day: '2026-12-31', time: '09:00' }), zone, 'Not/AZone')
    expect(made.plan?.when).toEqual({ kind: 'once', at: at(9, 0, 31).toISOString() })
  })

  it('on days, another time: as typed, for the hub to read by its zone', () => {
    const was = opened(there({ when: { kind: 'daily', time: '02:00', days: [] } }))
    expect(changed({ ...was.form, time: '03:30' }, was, zone).plan?.when).toEqual({ kind: 'daily', time: '03:30', days: [] })
  })
})

describe('the time here, beside a time by the hub’s clock', () => {
  const [LA, NY] = ['America/Los_Angeles', 'America/New_York']
  // Monday 4 January 2027: 12:00 in Los Angeles, 15:00 in New York.
  const noon = Date.parse('2027-01-04T20:00:00Z')
  const on = (time: string, days: FormDraft['days']): Partial<FormDraft> => ({ when: 'repeats', unit: 'days', time, days })
  const once = (day: string, time: string): Partial<FormDraft> => ({ when: 'once', day, time })
  const WEEKDAYS: FormDraft['days'] = ['mon', 'tue', 'wed', 'thu', 'fri']
  it.each([
    ['(08:00 here)', once('2027-01-05', '05:00'), LA, NY],
    ['(Tue 02:45 here)', once('2027-01-04', '23:45'), LA, NY],
    ['(Mon 22:00 here)', once('2027-01-05', '01:00'), NY, LA],
    ['(12:00 here)', on('09:00', WEEKDAYS), LA, NY],
    ['(Tue-Sat 02:45 here)', on('23:45', WEEKDAYS), LA, NY],
    // nothing to say: every so many minutes, from outside, one clock, a zone not known, not filled in
    ['', { when: 'repeats', unit: 'minutes', every: '10' }, LA, NY],
    ['', { when: 'outside' }, LA, NY],
    ['', once('2027-01-05', '05:00'), LA, LA],
    ['', once('2027-01-05', '05:00'), 'Not/A_Zone', NY],
    ['', on('09:00', WEEKDAYS), 'Not/A_Zone', NY],
    ['', on('09:00', WEEKDAYS), null, NY],
    ['', once('', '05:00'), LA, NY],
    ['', once('2027-01-05', ''), LA, NY],
    ['', on('', WEEKDAYS), LA, NY],
    ['', on('09:00', []), LA, NY],
  ] as [string, Partial<FormDraft>, string | null, string][])('%s: %o, %s read in %s', (words, more, zone, reader) => {
    expect(timeHere(form(more), zone, noon, reader)).toBe(words)
  })

  it.each(['0002-01-05', '0020-01-05', '0202-01-05'])('a year half typed says nothing: %s', (day) => {
    expect(timeHere(form(once(day, '23:45')), LA, noon, NY)).toBe('')
    expect(timeHere(form(once(day, '01:00')), NY, noon, LA)).toBe('')
  })

  it('the last day a date field takes is in the next year here', () => {
    expect(timeHere(form(once('9999-12-31', '23:45')), LA, noon, NY)).toBe('(1 Jan 02:45 here)')
  })
})

describe('what is wrong', () => {
  const wrong = (more: Partial<FormDraft>, was?: Opened) => formProblems(form(more), now, zone, was)
  it('says it for its field', () => {
    expect(wrong({ day: '2026-12-31' })).toEqual({})
    expect(wrong({ day: '2026-12-30', time: '14:20' })).toEqual({ when: 'This time is past.' })
    expect(wrong({ day: '', time: '14:20' }).when).toBeTruthy()
    expect(wrong({ when: 'repeats', every: '0' }).when).toBeTruthy()
    expect(wrong({ when: 'repeats', every: '1.5' }).when).toBeTruthy()
    expect(wrong({ when: 'repeats', unit: 'days', days: [] })).toEqual({ days: 'Pick a day.' })
    expect(wrong({ when: 'repeats', ends: 'count', count: 'x' }).count).toBeTruthy()
    expect(wrong({ when: 'repeats', ends: 'date', lastDay: '2026-12-29' }).lastDay).toBe('This day is past.')
    expect(wrong({ when: 'repeats', instruction: ' ', to: '' })).toMatchObject({ instruction: expect.any(String), to: 'Choose a session.' })
    // what is only for events from outside is not asked of a timer
    expect(wrong({ when: 'repeats', rate: '0', dedupe: true })).toEqual({})
    expect(wrong({ when: 'outside', rate: '0', instruction: '' })).toEqual({ rate: expect.any(String) })
  })

  it('a once time that has come is no mistake while its run waits; of one that ended it is', () => {
    const once = plan({ when: { kind: 'once', at: at(14).toISOString() }, next_at: null })
    const waits = opened(timer('check-ci', { instruction: 'x', plan: once }))
    expect(formProblems(waits.form, now, zone, waits)).toEqual({})
    const over = opened(timer('check-ci', { instruction: 'x', plan: { ...once, ended: { at: at(14).toISOString(), why: 'once' } } }))
    expect(formProblems(over.form, now, zone, over)).toEqual({ when: 'This time is past.' })
  })
})

it('reads a moment by another zone’s clock, over midnight', () => {
  expect(wallClock(Date.parse('2026-12-30T23:30:00Z'), 'Asia/Tokyo')).toEqual({ day: '2026-12-31', time: '08:30' })
  const t = timer('a', { plan: plan({ when: { kind: 'once', at: '2026-12-30T23:30:00Z' }, zone: 'Asia/Tokyo' }) })
  expect(formOf(t, now)).toMatchObject({ day: '2026-12-31', time: '08:30' })
})

describe('a name for what has none typed', () => {
  const named = (instruction: string, more: Partial<FormDraft> = {}, taken: string[] = []) =>
    nameFrom(form({ instruction, ...more }), taken)

  it('the first words of its text, never one that is there', () => {
    expect(named('Look at CI on the open pull request.')).toBe('look-at-ci')
    expect(named('Look at CI', {}, ['look-at-ci', 'look-at-ci-2'])).toBe('look-at-ci-3')
    expect(named("L'été à Paris")).toBe('lete-a-paris')
    expect(named('检查 CI 是否通过')).toBe('ci')
    expect(named(' ')).toBe('')
  })

  const on = (...days: FormDraft['days']): Partial<FormDraft> => ({ when: 'repeats', unit: 'days', time: '09:00', days })
  it.each([
    ['once-1620', { when: 'once', time: '16:20' }],
    ['every-10-min', { when: 'repeats', every: '10', unit: 'minutes' }],
    ['every-2-h', { when: 'repeats', every: '2', unit: 'hours' }],
    ['every-hour', { when: 'repeats', every: '1', unit: 'hours' }],
    ['every-90-s', { when: 'repeats', every: '90', unit: 'seconds' }],
    ['daily-0900', on('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')],
    ['weekdays-0900', on('mon', 'tue', 'wed', 'thu', 'fri')],
    ['weekends-0900', on('sat', 'sun')],
    ['mon-wed-0900', on('wed', 'mon')],
    ['from-outside', { when: 'outside' }],
    // not filled in yet
    ['once', { when: 'once', time: '' }],
    ['repeats', { when: 'repeats', every: '', unit: 'minutes' }],
    ['days-0900', on()],
  ] as [string, Partial<FormDraft>][])('no word in its text: %s', (name, more) => {
    expect(named('检查部署', more)).toBe(name)
    expect(named('检查部署', more, [name, `${name}-2`])).toBe(`${name}-3`)
    expect(name).toMatch(NAME_PATTERN)
  })
})
