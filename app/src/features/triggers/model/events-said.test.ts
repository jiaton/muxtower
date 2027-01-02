import { expect, it } from 'vitest'
import { at, byEvents, NOW, outside, plan, run, timer } from '../test/timers'
import { hasActiveTimer, hasClock, type TriggerEntry } from './order'
import { planAgain, sentPlan } from './form'
import { clockSaid, historyLines, isUnreadable, nextSaid, planText, signOf, wholeEnd } from './timing'

const now = NOW.getTime()
const ended = (why: 'archived' | 'runs') => ({ ended: { at: at(13).toISOString(), why } })

it('one that goes by what sessions do has no time, and can be read all the same', () => {
  const tell = byEvents('tell-me')
  expect(isUnreadable(tell)).toBe(false)
  expect(isUnreadable(timer('odd', { plan: plan({ when: null }) }))).toBe(true)
  expect(planText(tell, now)).toBe('when writer finishes')
  expect(planText(byEvents('few', {}, { ends: { when_done: false, runs: 50 } }), now)).toBe('when writer finishes, 50 runs')
  expect([wholeEnd(tell, now), nextSaid(tell, now)]).toEqual(['never', { words: '', asks: false }])
})

it('the clock is a timer’s sign alone, also in a session’s header', () => {
  const paused = byEvents('tell-me', { enabled: false, needs_owner: 'rounds' })
  expect([timer('a'), byEvents('b'), outside('c')].map(signOf)).toEqual(['clock', 'session', 'outside'])
  expect(signOf(timer('odd', { plan: plan({ when: null }) }))).toBe('clock') // a timer nobody can read now
  expect(clockSaid([paused], now)).toMatchObject({ words: 'paused', sign: 'session' })
  expect(clockSaid([paused, timer('a')], now)).toMatchObject({ sign: 'clock' })
})

it('a timer paused after three failures is said beside one that goes by what sessions do', () => {
  const failed = timer('backup', { enabled: false, paused_by: 'failures', needs_owner: 'failures', plan: plan({ next_at: null }) })
  expect(clockSaid([failed, byEvents('tell-me')], now)).toMatchObject({ words: 'paused', asks: true })
  expect(clockSaid([failed, timer('b', { plan: plan({ next_at: null }) })], now)).toBeNull() // between two runs of a timer
})

it('no clock for one without a time', () => {
  const entries = [{ key: 'a', trigger: byEvents('tell-me') } as TriggerEntry]
  expect([hasClock(entries), hasActiveTimer(entries)]).toEqual([false, false])
})

it('paused as nobody was there: it asks for the owner', () => {
  const paused = (needs_owner: 'rounds' | 'away') => nextSaid(byEvents('tell-me', { enabled: false, needs_owner }), now)
  expect(paused('rounds')).toEqual({ words: 'paused: 10 rounds', asks: true })
  expect(paused('away')).toEqual({ words: 'paused: 14 days', asks: true })
})

it('ended as all it waited for are gone, or as its maker is', () => {
  const first = [{ session_id: 'writer', name: 'writer', gone: true }]
  expect(nextSaid(byEvents('a', { watched: { count: 1, first } }, ended('archived')), now).words).toBe('ended, no session left')
  expect(nextSaid(byEvents('a', {}, ended('archived')), now).words).toBe('ended, session archived')
})

it('its history: a round that was stopped, which round it was, and what set it off', () => {
  const told = (count: number) => ({
    count,
    what: 'finished' as const,
    first: [{ session_id: 'writer', name: 'writer' }],
  })
  const runs = [
    run(4, at(14, 0), { by: 'event', result: 'skipped', stopped: 'round', number: null }),
    run(3, at(13, 50), { by: 'event', result: 'finished', round: 10, told: told(3) }),
    run(2, at(13, 40), { by: 'event', result: 'finished', told: told(1) }),
  ]
  const lines = (any: boolean) => historyLines(runs, now, any).map((l) => [l.stopped, l.words, l.note])
  expect(lines(false)).toEqual([
    [true, 'stopped', 'would go round again'],
    [false, 'finished', 'round 10 · 3 sessions finished'],
    [false, 'finished', ''],
  ])
  expect(lines(true)[2]).toEqual([false, 'finished', 'writer finished']) // any of a project: which one it was
})

it('every plan sent names its events, null by the clock; started again it keeps them, but not with a session gone', () => {
  const timed = plan()
  expect(sentPlan({ when: timed.when, ends: timed.ends, tell: timed.tell })).toMatchObject({ when: timed.when, events: null })
  const again = planAgain(byEvents('tell-me', {}, ended('runs')), now)
  expect(again).toMatchObject({ when: null, events: { sessions: ['writer'], on: ['finished'] } })
  expect(again).not.toHaveProperty('hold_back')
  expect(planAgain(byEvents('tell-me', {}, ended('archived')), now)).toBeNull()
})
