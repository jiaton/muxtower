import { describe, expect, it } from 'vitest'
import type { Trigger } from '@/lib/api/types'
import { NOW, at, outside, plan, run, timer } from '../test/timers'
import {
  clockSaid,
  dayTime,
  endsText,
  historyLines,
  lastSaid,
  nextSaid,
  runsADay,
  scheduleText,
  timeUntil,
  whenText,
  wroteAgo,
} from './timing'

const now = NOW.getTime()
const here = plan().zone

/** Only a push, at a single time, first tried `first`. */
const reminder = (first: Date) =>
  timer('a', {
    action: { kind: 'notify' },
    session_id: null,
    plan: plan({ when: { kind: 'once', at: first.toISOString() }, next_at: null }),
    run: run(1, first, { state: 'waiting', result: null, ended_at: null, session_id: null }),
  })

describe('when a trigger goes off, in words', () => {
  it.each([
    [{ kind: 'once', at: at(16, 20).toISOString() }, 'once, 16:20'],
    [{ kind: 'once', at: at(9, 0, 31).toISOString() }, 'once, tomorrow 09:00'],
    [{ kind: 'every', seconds: 30 }, 'every 30 s'],
    [{ kind: 'every', seconds: 600 }, 'every 10 min'],
    [{ kind: 'every', seconds: 3600 }, 'every hour'],
    [{ kind: 'every', seconds: 7200 }, 'every 2 h'],
    [{ kind: 'every', seconds: 5400 }, 'every 90 min'],
    [{ kind: 'every', seconds: 86400 }, 'every 24 h'],
    [{ kind: 'every', seconds: 90 }, 'every 90 s'],
    [{ kind: 'daily', time: '02:00', days: [] }, 'every day 02:00'],
    [{ kind: 'daily', time: '02:00', days: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] }, 'every day 02:00'],
    [{ kind: 'daily', time: '09:00', days: ['mon', 'tue', 'wed', 'thu', 'fri'] }, 'weekdays 09:00'],
    [{ kind: 'daily', time: '10:30', days: ['sat', 'sun'] }, 'weekends 10:30'],
    [{ kind: 'daily', time: '14:00', days: ['wed'] }, 'Wed 14:00'],
    [{ kind: 'daily', time: '14:00', days: ['mon', 'thu'] }, 'Mon, Thu 14:00'],
  ] as const)('%o: %s', (when, words) => {
    expect(whenText(when as never, here, now, null, here)).toBe(words)
  })

  it('names the zone only where its clock is not the reader’s', () => {
    const daily = { kind: 'daily', time: '09:00', days: [] } as const
    const said = (zone: string, when: object = daily) => whenText(when as never, zone, now, null, 'Europe/Berlin')
    expect(said('Asia/Tokyo')).toBe('every day 09:00 Tokyo (01:00 here)')
    expect(said('Europe/Paris')).toBe('every day 09:00') // the same clock all year
    expect(said('Africa/Lagos')).toBe('every day 09:00 Lagos (09:00 here)') // the same only in winter
    expect(said('Asia/Tokyo', { kind: 'every', seconds: 600 })).toBe('every 10 min')
    // No clock to go by: what is certain.
    expect(said('Not/AZone')).toBe('every day 09:00 AZone')
    expect(said('Not/AZone', { kind: 'once', at: at(16, 20).toISOString() })).toBe('once, 16:20')
  })

  const [LA, NY] = ['America/Los_Angeles', 'America/New_York']
  // Monday 4 January 2027: 12:00 in Los Angeles, 15:00 in New York.
  const noon = Date.parse('2027-01-04T20:00:00Z')
  const daily = (time: string, days: string[] = []) => ({ kind: 'daily', time, days })
  const MON_TO_FRI = ['mon', 'tue', 'wed', 'thu', 'fri']
  it.each([
    ['every day 02:00 Los Angeles (05:00 here)', daily('02:00'), LA, NY],
    ['weekdays 23:45 Los Angeles (Tue-Sat 02:45 here)', daily('23:45', MON_TO_FRI), LA, NY],
    ['every day 05:00 New York (02:00 here)', daily('05:00'), NY, LA],
    ['weekdays 01:00 New York (Sun-Thu 22:00 here)', daily('01:00', MON_TO_FRI), NY, LA],
    ['Mon, Wed 23:45 Los Angeles (Tue, Thu 02:45 here)', daily('23:45', ['mon', 'wed']), LA, NY],
    ['weekends 23:45 Los Angeles (Sun, Mon 02:45 here)', daily('23:45', ['sat', 'sun']), LA, NY],
    ['every day 23:45 Los Angeles (02:45 here)', daily('23:45'), LA, NY],
  ])('says its own time and the time here: %s', (words, when, zone, reader) => {
    expect(whenText(when as never, zone, noon, null, reader)).toBe(words)
  })

  it('once, with its day there', () => {
    const once = (at: string, now = noon, zone = LA, reader = NY) => whenText({ kind: 'once', at }, zone, now, at, reader)
    expect(once('2027-01-05T00:00:00Z')).toBe('once, 16:00 Los Angeles (19:00 here)')
    expect(once('2027-01-05T13:00:00Z')).toBe('once, tomorrow 05:00 Los Angeles (08:00 here)')
    expect(once('2027-01-05T07:45:00Z')).toBe('once, Mon 23:45 Los Angeles (Tue 02:45 here)')
    expect(once('2027-01-21T07:45:00Z')).toBe('once, 20 Jan 23:45 Los Angeles (21 Jan 02:45 here)')
    expect(once('2027-01-05T06:00:00Z', noon, NY, LA)).toBe('once, Tue 01:00 New York (Mon 22:00 here)')
    // Already Tuesday in New York: no "tomorrow", which would be Wednesday to who reads it there.
    const late = Date.parse('2027-01-05T07:30:00Z')
    expect(once('2027-01-05T13:00:00Z', late)).toBe('once, Tue 05:00 Los Angeles (08:00 here)')
  })

  it('the time here is that of its next run, over a change of summer time in only one of the two', () => {
    // Los Angeles goes to summer time on 14 March 2027, Berlin on 28 March.
    const friday = Date.parse('2027-03-12T18:00:00Z')
    const said = (when: object, now: number, next: string | null = null) => whenText(when as never, LA, now, next, 'Europe/Berlin')
    expect(said(daily('09:00'), friday)).toBe('every day 09:00 Los Angeles (18:00 here)')
    expect(said(daily('09:00', ['mon']), friday)).toBe('Mon 09:00 Los Angeles (17:00 here)')
    expect(said(daily('09:00', ['mon']), friday, '2027-03-15T16:00:00Z')).toBe('Mon 09:00 Los Angeles (17:00 here)')
    expect(said(daily('09:00'), Date.parse('2027-03-28T18:00:00Z'))).toBe('every day 09:00 Los Angeles (18:00 here)')
  })

  it('a last day is named with its city only where the clocks differ', () => {
    expect(endsText({ when_done: false, on: '2027-01-31' }, 'Los Angeles')).toBe('until 31 Jan Los Angeles')
  })

  it('counts the runs a day', () => {
    expect(runsADay({ kind: 'every', seconds: 600 })).toBe(144)
    expect(runsADay({ kind: 'every', seconds: 3600 })).toBe(24)
    expect(runsADay({ kind: 'daily', time: '09:00', days: [] })).toBe(1)
    expect(runsADay({ kind: 'once', at: at(16).toISOString() })).toBe(0)
  })

  it('says when it ends', () => {
    expect(endsText({ when_done: false })).toBe('')
    expect(endsText({ when_done: true })).toBe('until done')
    expect(endsText({ when_done: false, runs: 50 })).toBe('50 runs')
    expect(endsText({ when_done: false, runs: 1 })).toBe('1 run')
    expect(endsText({ when_done: true, runs: 50, on: '2027-01-31' })).toBe('until done, 50 runs, until 31 Jan')
  })
})

describe('the next time', () => {
  it.each([
    [at(14, 20), 'now'],
    [at(14, 24), 'in 4 min'],
    [at(15, 19), 'in 59 min'],
    [at(15, 20), 'in 1 h'],
    [at(16, 0), 'in 1 h 40 min'],
    [at(16, 20), 'in 2 h'],
    [at(17, 20), '17:20'],
    [at(0, 5, 31), 'tomorrow 00:05'],
    [at(9, 0, 4, 0, 2027), 'Mon 09:00'],
    [at(9, 0, 31, 0, 2027), '31 Jan 09:00'],
  ])('%s: %s', (when, words) => expect(timeUntil(when.toISOString(), now)).toBe(words))

  it.each([
    ['its next time', timer('a'), 'in 4 min', false],
    ['waits for approval', outside('a', { approval: { state: 'pending' }, needs_owner: 'approval' }), 'waits for your approval', true],
    ['waits for approval, on an older hub', outside('a', { approval: { state: 'pending' } }), 'waits for your approval', true],
    ['rejected', outside('a', { approval: { state: 'rejected' } }), 'rejected', false],
    ['paused itself', timer('a', { enabled: false, paused_by: 'failures', needs_owner: 'failures' }), 'paused', true],
    ['its mode is gone', timer('a', { enabled: false, paused_by: 'mode', needs_owner: 'mode' }), 'paused', true],
    ['paused by hand', timer('a', { enabled: false, paused_by: 'owner' }), 'paused', false],
    ['from outside', outside('a'), '', false],
    ['from outside, paused', outside('a', { enabled: false }), 'paused', false],
    ['waits', timer('a', { run: run(7, at(14, 20), { state: 'waiting', result: null, number: null, handed_at: null }) }), 'waiting', false],
    ['a reminder no device took', reminder(at(14)), 'no device yet', false],
    ['that one, paused', { ...reminder(at(14)), enabled: false }, 'paused', false],
    ['waits with a number, but for a session', timer('a', { run: run(7, at(14), { state: 'waiting', result: null }) }), 'waiting', false],
    ['handed over', timer('a', { run: run(7, at(14, 20), { state: 'queued', result: null }) }), 'waiting', false],
    ['goes', timer('a', { run: run(7, at(14, 20), { state: 'going', result: null }) }), 'running', false],
    ['ended: runs', timer('a', { plan: plan({ runs: 50, ended: { at: at(9).toISOString(), why: 'runs' } }) }), 'ended, 50 runs', false],
    ['ended: date', timer('a', { plan: plan({ ended: { at: at(9).toISOString(), why: 'date' } }) }), 'ended 30 Dec', false],
    ['ended: done', timer('a', { plan: plan({ ended: { at: at(9).toISOString(), why: 'done' } }) }), 'done', false],
    ['ended: once', timer('a', { plan: plan({ ended: { at: at(9).toISOString(), why: 'once' } }) }), 'done', false],
    [
      'ended with its session',
      timer('a', { plan: plan({ ended: { at: at(9).toISOString(), why: 'archived' } }) }),
      'ended, session archived',
      false,
    ],
    [
      'ended, whatever `enabled` says',
      timer('a', { enabled: false, plan: plan({ ended: { at: at(9).toISOString(), why: 'done' } }) }),
      'done',
      false,
    ],
    ['a schedule the hub cannot read', timer('a', { enabled: false, plan: plan({ when: null, next_at: null }) }), '', false],
    ['no time known', timer('a', { plan: plan({ next_at: null }) }), '', false],
  ] as const)('%s', (_, trigger, words, asks) => expect(nextSaid(trigger as never, now)).toEqual({ words, asks }))
})

it('says that a schedule cannot be read, and nothing about a time', () => {
  const t = timer('a', { enabled: false, plan: plan({ when: null, next_at: null }), last_run: run(6, at(14, 14)) })
  expect(scheduleText(t, now)).toBe("This muxtower can't read its schedule")
  expect(lastSaid(t, now)).toBeNull()
  expect(scheduleText(outside('a'), now)).toBe('from outside')
})

it.each([
  [at(14, 5), '15:05, once writer is quiet', '15:05, once quiet'],
  [at(13, 10), 'once writer is quiet', 'once quiet'], // an hour ago and more: the hub looks again in a moment
  [null, 'once writer is quiet', 'once quiet'],
])('a run that waits until the owner has not written for an hour: %s; in a row without the name', (wrote, words, short) => {
  const t = timer('notes', { run: run(2, at(14), { state: 'waiting', result: null, reason: 'not_quiet', handed_at: null }) })
  expect(nextSaid(t, now, { name: 'writer', owner_wrote_at: wrote?.toISOString() ?? null })).toEqual({ words, short, asks: false })
  expect(nextSaid(t, now).words).toBe('waiting')
})

it.each([
  [at(14, 10), '10 minutes ago'],
  [at(14, 19), '1 minute ago'],
  [at(14, 20), 'just now'],
  [at(14, 21), 'just now'], // the hub's clock is ahead
  [at(13, 15), 'at 13:15'],
])('how long ago the owner wrote: %s', (wrote, words) => {
  expect(wroteAgo(wrote.toISOString(), now)).toBe(words)
})

describe('the clock in a session’s header', () => {
  const next = (when: Date, name = 'a') => timer(name, { plan: plan({ next_at: when.toISOString() }) })
  const words = (...triggers: Trigger[]) => clockSaid(triggers, now)?.words
  it.each([
    [at(14, 20), 'now'],
    [at(14, 24), '4 min'],
    [at(15, 19), '59 min'],
    [at(16, 20), '16:20'],
    [at(2, 0, 31), '02:00'], // tonight
    [at(9, 0, 31), 'Thu'],
    [at(9, 0, 4, 0, 2027), 'Mon'],
    [at(9, 0, 31, 0, 2027), '31 Jan'],
  ])('%s', (when, text) => {
    expect(words(next(when))).toBe(text)
    expect(text.length).toBeLessThanOrEqual(6)
  })

  it('the soonest of several, named whole in its label', () => {
    expect(clockSaid([next(at(9, 0, 4, 0, 2027), 'far'), next(at(14, 24), 'near')], now)).toEqual({ words: '4 min', label: 'Next run in 4 min: near', asks: false, sign: 'clock' }) // prettier-ignore
  })

  it('a run that goes or waits before any time; why it waits is in the label', () => {
    const waits = timer('b', { run: run(7, at(14, 14), { state: 'waiting', result: null, reason: 'busy', number: null, handed_at: null }) })
    expect(clockSaid([next(at(14, 24)), waits], now)).toMatchObject({ words: 'waits', label: 'Waits: b, the session is busy' })
    const going = timer('c', { run: run(8, at(14, 14), { state: 'going', result: null }) })
    expect(words(waits, going)).toBe('now')
  })

  it('none that will go off: only one that paused itself is said', () => {
    const failed = timer('a', { enabled: false, paused_by: 'failures', needs_owner: 'failures', plan: plan({ next_at: null }) })
    expect(clockSaid([failed], now)).toEqual({ words: 'paused', label: 'Paused after 3 failures: a', asks: true, sign: 'clock' })
    expect(words(failed, next(at(14, 24)))).toBe('4 min')
    expect(words(timer('a', { enabled: false, paused_by: 'owner' }), outside('b'))).toBeUndefined()
    expect(words(timer('a', { plan: plan({ next_at: null }) }))).toBeUndefined() // for a moment, between two runs
  })
})

describe('the last run', () => {
  it('says its result and when', () => {
    expect(lastSaid(timer('a'), now)).toEqual({ result: null, words: 'not run yet' })
    expect(lastSaid(timer('a', { last_run: run(6, at(14, 14)) }), now)).toEqual({ result: 'nothing_new', words: 'nothing new 14:14' })
    expect(lastSaid(timer('a', { last_run: run(6, at(2), { result: 'failed' }) }), now)).toEqual({
      result: 'failed',
      words: 'failed 02:00',
    })
    expect(lastSaid(outside('a', { last_fired_at: at(18, 5, 29).toISOString(), last_outcome: 'delivered' }), now)).toEqual({
      result: 'finished',
      words: 'delivered yesterday',
    })
    expect(lastSaid(outside('a', { last_fired_at: at(9).toISOString(), last_outcome: 'rate_limited' }), now)).toEqual({
      result: 'skipped',
      words: 'rate limited 09:00',
    })
    expect(lastSaid(outside('a'), now)).toBeNull()
    const waits = { approval: { state: 'pending' }, last_fired_at: at(9).toISOString(), last_outcome: 'not_approved' } as const
    expect(lastSaid(outside('a', waits), now)).toBeNull() // said at its name already
  })

  it('names the day as far as it must', () => {
    expect(dayTime(at(16, 30, 28).toISOString(), now)).toBe('Mon 16:30')
    expect(dayTime(at(14, 3, 23).toISOString(), now)).toBe('23 Dec 14:03')
  })
})

describe('the history', () => {
  it('folds what was equal and had nothing to say, and keeps every finding and failure a line of its own', () => {
    const quiet = [14, 4].map((m) => run(20 + m, at(14, m))).concat([54, 44, 34, 24].map((m) => run(m, at(13, m))))
    const lines = historyLines(
      [
        ...quiet,
        run(12, at(13, 14), { result: 'finished' }),
        run(11, at(13, 10), { result: 'finished' }),
        run(0, at(13, 4), { number: null, result: 'skipped', reason: 'previous', handed_at: null, times: 2 }),
        run(0, at(12, 54), { number: null, result: 'skipped', reason: 'previous', handed_at: null }),
        run(9, at(12, 4), { result: 'finished', late: true, reason: 'offline', handed_at: at(12, 57).toISOString() }),
        run(8, at(11, 4), { result: 'failed', detail: 'the turn failed' }),
        run(7, at(11, 2), { by: 'now', result: 'not_known' }),
      ],
      now,
    )
    expect(lines.map((l) => [l.words, l.note, l.time])).toEqual([
      ['nothing new ×6', '', '13:24–14:14'],
      ['finished', '', '13:14'],
      ['finished', '', '13:10'],
      ['skipped ×3', 'the one before was still going', '12:54–13:04'],
      ['finished', 'ran late, planned 12:04', '12:57'],
      ['failed', 'the turn failed', '11:04'],
      ['not known', 'Run now', '11:02'],
    ])
  })

  it('several times skipped at once say the first and the last', () => {
    const missed = run(0, at(12, 0), {
      number: null,
      result: 'skipped',
      reason: 'hub_off',
      handed_at: null,
      ended_at: at(14, 10).toISOString(),
      times: 14,
    })
    expect(historyLines([missed], now).map((l) => [l.words, l.time])).toEqual([['skipped ×14', '12:00–14:10']])
  })

  it('runs that each started a session of their own keep a line each', () => {
    const lines = historyLines([run(2, at(14), { session_id: 's-2' }), run(1, at(13), { session_id: 's-1' })], now)
    expect(lines.map((l) => l.sessionId)).toEqual(['s-2', 's-1'])
  })

  it('says that its session could not start fresh, and names the session of each run', () => {
    const lines = historyLines([run(2, at(14, 3), { result: 'finished', fresh: 'failed', session_id: 's-2' }), run(1, at(13, 3), { result: 'finished', fresh: 'cleared' })], now) // prettier-ignore
    expect(lines.map((l) => [l.note, l.sessionId])).toEqual([['no fresh start', 's-2'], ['', 'builder']]) // prettier-ignore
  })

  it('names the three sessions that kept a new one from starting', () => {
    const skipped = run(0, at(14), { number: null, result: 'skipped', reason: 'sessions', handed_at: null, session_id: null, detail: 'notes 1, notes 2, notes 3' }) // prettier-ignore
    expect(historyLines([skipped], now).map((l) => [l.words, l.note])).toEqual([['skipped', 'three of its sessions were still open: notes 1, notes 2, notes 3']]) // prettier-ignore
  })

  // The hub's own words, in its `detail`.
  it.each([
    ['failed', 'no device took the push'],
    ['failed', 'no device has notifications on'],
    ['not_known', null], // its words are in the push alone
  ] as const)('a reminder that came to nothing, %s: %s', (result, detail) => {
    const [line] = historyLines([run(1, at(14), { result, detail, session_id: null })], now)
    expect([line!.words, line!.note]).toEqual([result === 'failed' ? 'failed' : 'not known', detail ?? ''])
  })

  it.each([
    [at(14), 'no device took it yet, tries again until 15:00'],
    [at(23, 30), 'no device took it yet, tries again until tomorrow 00:30'],
  ])('a reminder no device took, first tried %s: until an hour after that', (first, note) => {
    const [line] = historyLines([reminder(first).run!], Math.max(now, first.getTime() + 60_000))
    expect([line!.result, line!.words, line!.note]).toEqual([null, 'waiting', note])
  })

  it('says what a run that has not ended waits for', () => {
    const lines = historyLines(
      [
        run(2, at(14, 20), { state: 'waiting', result: null, reason: 'prompt', handed_at: null }),
        run(1, at(14, 10), { state: 'going', result: null }),
      ],
      now,
    )
    expect(lines.map((l) => [l.result, l.words, l.note])).toEqual([
      [null, 'waiting', 'a prompt is open'],
      [null, 'running', ''],
    ])
  })
})
