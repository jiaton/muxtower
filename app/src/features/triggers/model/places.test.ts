import { expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { session } from '../test/hub'
import { timer } from '../test/timers'
import { makerText } from './maker'
import { canStartFresh, hasPlaces, modeNote } from './places'

const MODES = [
  { id: 'plan', label: 'Plan first', dangerous: false },
  { id: 'auto', label: 'Auto', dangerous: false },
  { id: 'bypass', label: 'Bypass', dangerous: true },
]

it('a hub says what its timers can do; one that says nothing has them for a session alone', () => {
  expect([null, undefined, { level: 1 }, {} as { level: number }, { level: 2 }, { level: 3 }].map(hasPlaces)).toEqual([
    false, false, false, false, true, true,
  ]) // prettier-ignore
})

it('a fresh start is offered where each session it means can do it', () => {
  const session = (fresh_start: boolean) => ({ capabilities: { fresh_start } }) as Session
  expect(canStartFresh([session(true)])).toBe(true)
  expect(canStartFresh([session(true), session(false)])).toBe(false)
  expect(canStartFresh([])).toBe(false)
})

it.each([
  ['auto', 'plan', true, { label: 'Auto', above: true, stands: true }],
  ['auto', 'auto', true, null],
  ['plan', 'auto', true, null],
  ['agent', 'plan', true, null],
  // The default is not known: another machine's, or what the agent's own settings say.
  ['auto', 'plan', false, { label: 'Auto', above: false, stands: false }],
  ['bypass', 'plan', false, { label: 'Bypass', above: false, stands: true }],
  ['auto', 'agent', true, { label: 'Auto', above: false, stands: false }],
  ['bypass', 'agent', true, { label: 'Bypass', above: false, stands: true }],
])('%s where the default is %s (known: %s)', (mode, default_mode, known, note) => {
  expect(modeNote({ permission_modes: MODES, default_mode }, known, mode)).toEqual(note)
})

it('who made it: the concierge’s for others by the hub’s word, whichever session that was; its own by the one that runs', () => {
  const sessions = [
    session('helper', { role: 'concierge' }),
    session('before', { role: 'concierge', archived_at: '2026-12-01T00:00:00Z' }),
    session('builder'),
  ]
  const by = (origin: object) => makerText(timer('a', { origin: origin as never }), (id) => sessions.find((s) => s.id === id))
  expect(by({ kind: 'agent', session_id: 'long-gone', concierge: true })).toBe('by the Concierge')
  expect(by({ kind: 'agent', session_id: 'helper', concierge: false })).toBe('by the Concierge')
  expect(by({ kind: 'agent', session_id: 'before', concierge: false })).toBe('by the agent') // not handed on yet
  expect(by({ kind: 'agent', session_id: 'long-gone', concierge: false })).toBe('by the agent')
  expect(by({ kind: 'agent', session_id: 'builder' })).toBe('by the agent') // an older hub
  expect(by({ kind: 'owner', concierge: false })).toBeNull()
})
