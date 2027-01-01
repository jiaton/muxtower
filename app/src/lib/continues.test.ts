import { expect, it } from 'vitest'
import type { Continues, Session } from '@/lib/api/types'
import { cardOf, continuesOf, promptOf, quietLine, rowLine, shownState } from './continues'

const now = new Date(2027, 0, 6, 14, 20).getTime()
const lifts = (day: number, hour: number, minute: number) => new Date(2027, 0, day, hour, minute).toISOString()
const waits: Continues = { state: 'waits', by: 'agent', at: lifts(6, 15, 45), unseen: false, holds: false }
const failed = {
  state: 'error',
  needs_attention: true,
  pending: { state: 'error', error: { kind: 'usage_limit', since: lifts(6, 14, 0) } },
}
const session = (more: object) => ({ ...failed, ...more }) as unknown as Session

it.each([
  ['today', lifts(6, 15, 45), 'at 15:45', 'Usage limit. Continues 15:45', 'Limit · 15:45'],
  ['tomorrow', lifts(7, 9, 0), 'tomorrow 09:00', 'Usage limit. Continues tomorrow 09:00', 'Limit · tomorrow 09:00'],
])('waits for the limit to lift: %s', (_, at, when, whole, short) => {
  expect(quietLine({ ...waits, at }, now)).toBe(`Usage limit. Continues by itself ${when}.`)
  expect(rowLine({ ...waits, at }, now)).toEqual({ whole, short })
})

it('over, and not gone on; where its computer is offline, that it may have', () => {
  const over = { ...waits, state: 'over' } as const
  expect(cardOf(over, now, true)?.then).toBe('It has not continued. Send a message to go on.')
  expect(rowLine(over, now).whole).toBe('Limit over, not continued')
  expect(cardOf({ ...over, unseen: true }, now, true)?.then).toBe('Its computer is offline, so it may have continued or not.')
})

it('the header goes by what the daemon says alone: a usage limit without it is an error as before', () => {
  expect(shownState(session({ continues: waits, needs_you: false }))).toEqual({
    label: 'Usage limit',
    tone: 'idle',
  })
  expect(shownState(session({ continues: waits, needs_you: true }))).toEqual({ label: 'Usage limit', tone: 'needs_permission' })
  expect(shownState(session({ continues: { ...waits, state: 'over' } }))).toEqual({ label: 'Needs you', tone: 'needs_permission' })
  const newer = [
    { ...waits, state: 'asks' },
    { ...waits, by: 'cloud' },
  ]
  for (const more of [{}, { continues: null }, { runtime: 'claude-code' }, ...newer.map((continues) => ({ continues }))]) {
    expect(continuesOf(session(more))).toBeNull()
    expect(shownState(session(more))).toEqual({ label: 'Error', tone: 'error' })
  }
  expect(shownState(session({ state: 'needs_permission', pending: { kind: 'dialog' } })).label).toBe('In a dialog')
})

it('its failed turn is no prompt while it waits, though it needs attention still; it is one once that is over', () => {
  expect(promptOf(session({ continues: waits }))).toBeNull()
  expect(promptOf(session({ continues: { ...waits, state: 'over' } }))).toBe(failed.pending)
  expect(promptOf(session({}))).toBe(failed.pending)
  expect(promptOf(session({ needs_attention: false }))).toBeNull()
})

it('over counts by itself: the hub says no `needs_attention` of a session whose computer is offline', () => {
  const offline = { needs_attention: false, offline: true, continues: { ...waits, state: 'over', unseen: true } }
  expect(promptOf(session(offline))).toBe(failed.pending)
  expect(promptOf(session({ ...offline, pending: null }))).toMatchObject({ state: 'error', options: [], questions: [] })
  expect(promptOf(session({ ...offline, continues: { ...waits, unseen: false } }))).toBeNull()
  expect(promptOf(session({ ...offline, continues: null }))).toBeNull()
})
