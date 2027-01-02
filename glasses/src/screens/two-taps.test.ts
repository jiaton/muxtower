import type { Session } from '@/hub/types'
import { expect, it } from 'vitest'
import { initialNav, keepArmed, type AppState } from '@/state/model'
import { NOW, appState, session, waiting } from '@/test/fixtures'
import { menuAct } from '.'
import { sessionAct, sessionView } from './session'

// A choice takes two taps, and both are for one request: the first one names it, and the hub is told which it was.

const AT = '2026-10-18T11:00:00Z'
const asks = (detail: string, request_id: string | null, over: Partial<NonNullable<Session['pending']>> = {}) => {
  const s = waiting('a', AT)
  return { ...s, pending: { ...s.pending!, detail, request_id, ...over } }
}
const question = (request_id: string, text = 'Which database?') =>
  session('a', {
    state: 'needs_answer',
    needs_attention: true,
    pending: {
      state: 'needs_answer',
      request_id,
      options: [],
      questions: [{ question: text, options: [{ label: 'SQLite' }, { label: 'Postgres' }] }],
    } as unknown as Session['pending'],
  })

const opened = (s: Session): AppState => appState([s], { nav: { ...initialNav(), stack: [{ screen: 'session' as const, id: 'a' }] } })
const tap = (state: AppState) => {
  const out = sessionAct(state, 'a', 'select')
  return { state: { ...state, nav: out.nav }, command: out.command }
}
const becomes = (state: AppState, s: Session): AppState => ({ ...state, sessions: [s], nav: keepArmed(state.nav, [s]) })

it.each([
  ['the same request', asks('make build', 'c-1'), { type: 'approve', id: 'a', option: 'allow', expected: 'c-1' }],
  ['one from a hub without ids', asks('make build', null), { type: 'approve', id: 'a', option: 'allow' }],
  ['a question', question('q-1'), { type: 'answer', id: 'a', answers: [['SQLite']], expected: 'q-1' }],
])('two taps on %s choose, and name it', (_, s, command) => {
  const first = tap(opened(s))
  expect(first.command).toBeUndefined()
  expect(sessionView(first.state, 'a', NOW).footer).toMatch(/^tap again: /)
  const told = becomes(first.state, { ...s, updated_at: '2026-10-18T11:59:00Z' } as Session) // told again in between
  expect(tap(told).command).toEqual(command)
})

it.each([
  ['another call', asks('make build', 'c-1'), asks('make release', 'c-2')],
  ['the same words asked anew', asks('make build', 'r-1'), asks('make build', 'r-2')],
  ['other words, from a hub without ids', asks('make build', null), asks('make release', null)],
  [
    'other choices under the same keys',
    asks('make build', null),
    asks('make build', null, { options: [{ key: 'allow', label: 'Always' }] }),
  ],
  ['another question with the same choices', question('q-1'), question('q-2', 'Which cache?')],
])('%s between the two taps: nothing is chosen', (_, before, after) => {
  const first = tap(opened(before))
  // Also where the list was read without the nav being looked at again.
  for (const changed of [becomes(first.state, after), { ...first.state, sessions: [after] }]) {
    expect(sessionView(changed, 'a', NOW).footer).not.toMatch(/tap again/)
    const second = tap(changed)
    expect(second.command).toBeUndefined()
    expect(sessionView(second.state, 'a', NOW).footer).toMatch(/^tap again: /) // it was the first tap of this one
    expect(tap(second.state).command).toMatchObject(after.pending!.request_id ? { expected: after.pending!.request_id } : { id: 'a' })
  }
})

it('a request that went away and came back takes two taps again', () => {
  const s = asks('make build', 'c-1')
  const first = tap(opened(s))
  const back = becomes(becomes(first.state, session('a')), s)
  expect(tap(back).command).toBeUndefined()
})

it('the menu denies the request on screen, by its name', () => {
  expect(menuAct(opened(asks('make build', 'c-1')), 1).command).toEqual({ type: 'deny', id: 'a', expected: 'c-1' })
  expect(menuAct(opened(asks('make build', null)), 1).command).toEqual({ type: 'deny', id: 'a' })
})
