import { expect, it } from 'vitest'
import type { Trigger } from '@/lib/api/types'
import { at, NOW } from '../test/timers'
import { circleText, eventsText, paceText, slowedSaid, toldText } from './events'

type WatchedNow = NonNullable<Trigger['watched']>

const now = NOW.getTime()
const named = (...names: string[]): WatchedNow => ({
  count: names.length,
  first: names.slice(0, 3).map((name) => ({ session_id: name, name, gone: false })),
})

it('says whose turns it waits for, and which', () => {
  const one = (watched: WatchedNow | null, more = {}) => eventsText({ sessions: ['x'], on: ['finished'], ...more }, watched)
  expect(one(named('writer'))).toBe('when writer finishes')
  expect(one(named('builder', 'writer'), { on: ['needs_owner', 'failed'] })).toBe('when builder or writer needs you or fails')
  expect(one(named('a', 'b', 'c'), { on: ['finished', 'needs_owner', 'failed'] })).toBe('when a, b or c finishes, needs you or fails')
  expect(one(named('a', 'b', 'c', 'd', 'e'))).toBe('when one of 5 sessions finishes')
  expect(one(null)).toBe('when one of its sessions finishes')
  expect(eventsText({ project: 'acme/shop', on: ['failed'] }, named())).toBe('when any session of shop fails') // nobody there now
})

it('says how often only where that is often, and no more than is counted', () => {
  expect([null, 23, 24, 96, 499, 500].map(paceText)).toEqual([
    '',
    '',
    '24 runs in 24 hours',
    '96 runs in 24 hours',
    '499 runs in 24 hours',
    '500 or more runs in 24 hours',
  ])
})

it('slowed: its next time only while it is to come', () => {
  const slowed = { gap: 600, runs: 50, next_from: at(14, 26).toISOString() } as const
  expect(slowedSaid(slowed, now)).toEqual({
    why: 'slowed down: 50 runs without you',
    next: 'next from 14:26',
    pace: 'at most one in 10 minutes',
  })
  expect(slowedSaid(slowed, at(14, 26).getTime()).next).toBe('')
  expect(slowedSaid({ gap: 3600, runs: 150, next_from: null }, now)).toMatchObject({ next: '', pace: 'at most one an hour' })
})

it('says what set a run off, counting sessions', () => {
  const first = named('builder', 'writer', 'keeper').first
  expect(toldText(null)).toBe('')
  expect(toldText({ count: 1, what: 'needs_owner', first: first.slice(0, 1) })).toBe('builder needed you')
  expect(toldText({ count: 3, what: 'finished', first })).toBe('3 sessions finished')
  expect(toldText({ count: 1, what: 'ended', first: first.slice(1, 2) })).toBe('writer ended') // archived, or gone
  expect(toldText({ count: 5, what: null, first })).toBe('5 sessions')
})

it('names whom it goes round with', () => {
  expect(circleText([])).toBe('')
  expect(circleText(['review-it'])).toBe('Goes round with review-it: one round, then it stops.')
  expect(circleText(['review-it', 'write-on'])).toBe('Goes round with review-it and write-on: one round, then it stops.')
})
