import { expect, it } from 'vitest'
import { plan, timer } from '../test/timers'
import { doesThere, whereText } from './where'

const named = (id: string) => (id === 'builder' ? 'writer' : undefined)

it.each([
  [timer('a'), 'writer'],
  [timer('a', { plan: plan({ fresh: 'quiet' }) }), 'writer, fresh start first'],
  [timer('a', { plan: plan({ fresh: 'always' }) }), 'writer, fresh start first'],
  [timer('a', { plan: plan({ fresh: 'quiet' }), no_session: 'archived' }), 'writer, session archived'],
  [timer('a', { action: { kind: 'notify' } }), 'only a push'],
])('where it goes: %#', (t, words) => {
  expect(whereText(t, named)).toBe(words)
})

it.each([
  [timer('a'), 'wakes writer'],
  [timer('a', { session_id: null, action: { kind: 'deliver', to: 'buyer@deals' } }), 'wakes buyer@deals'],
  [timer('a', { session_id: null, action: { kind: 'start', cwd: '/home/dev/code/shop' } as never }), 'a new session in ~/code/shop'],
  [timer('a', { session_id: null, action: { kind: 'notify' }, enabled: false }), 'a push to you · paused'],
  [timer('a', { approval: { state: 'pending' } }), 'wakes writer · not approved yet'],
])('what it does for the session that sets it off: %#', (t, words) => {
  expect(doesThere(t, named)).toBe(words)
})
