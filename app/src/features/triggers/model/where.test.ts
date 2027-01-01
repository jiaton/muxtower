import { expect, it } from 'vitest'
import { plan, timer } from '../test/timers'
import { whereText } from './where'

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
