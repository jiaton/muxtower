import { expect, it } from 'vitest'
import { at, outside, plan, timer } from '../test/timers'
import { afterConcierge } from './concierge-timers'

const ITS = { kind: 'agent' as const, session_id: 'helper', concierge: false }
const own = (name: string, more = {}) =>
  timer(name, { origin: ITS, action: { kind: 'deliver', to: 'helper' }, session_id: 'helper', ...more })
const forOther = (name: string, more = {}) => timer(name, { origin: { kind: 'agent', session_id: 'helper', concierge: true }, ...more })
const ended = { plan: plan({ ended: { at: at(9).toISOString(), why: 'done' as const } }) }

it.each([
  [[own('a'), own('b'), forOther('c'), forOther('d'), forOther('e')], 'Its own 2 timers end. The 3 it set for other sessions go on; see Triggers.'],
  [[own('a')], 'Its own timer ends.'],
  [[forOther('a')], 'The one it set for another session goes on; see Triggers.'],
  [[own('a', { enabled: false }), forOther('b', { enabled: false })], 'Its own timer ends. The one it set for another session goes on; see Triggers.'],
  // What it proposed, and the owner approved, goes on: only a push, a new session each time, one into another's.
  [[own('a'), timer('b', { origin: ITS, action: { kind: 'notify' }, session_id: null })], 'Its own timer ends.'],
  [[timer('a', { origin: ITS, action: { kind: 'start', runtime: 'claude-code' }, session_id: null }), timer('b', { origin: ITS })], ''],
  [[own('a', ended), forOther('b', ended)], ''],
  // The owner's, another agent's, and one from outside events are no timers of its.
  [[timer('a'), timer('b', { origin: { kind: 'agent', session_id: 'builder', concierge: false } }), outside('c', { origin: { kind: 'agent', session_id: 'helper', concierge: false } })], ''],
  [[], ''],
])('%#: what becomes of them as it is switched off', (triggers, words) => {
  expect(afterConcierge(triggers, 'helper')).toBe(words)
}) // prettier-ignore

it('those for others also of a concierge that is gone; its own only of the one that runs', () => {
  const before = { origin: { kind: 'agent' as const, session_id: 'gone', concierge: true } }
  expect(afterConcierge([timer('a', before), own('b')], null)).toBe('The one it set for another session goes on; see Triggers.')
})
