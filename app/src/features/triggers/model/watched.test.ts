import { expect, it } from 'vitest'
import { session } from '../test/hub'
import { byEvents } from '../test/timers'
import { NOTHING_WATCHED, picked, toggled, unseenOf, watchable, watchProblems } from './watched'

it('live sessions by project, those without one last', () => {
  const found = watchable([
    session('loose', { project: null }),
    session('writer'),
    session('buyer', { project: 'acme/deals' }),
    session('gone', { archived_at: '2027-01-01T00:00:00Z' }),
    session('builder'),
  ])
  expect(found.map((g) => [g.project.split('/').at(-1), g.sessions.map((s) => s.id)])).toEqual([
    ['deals', ['buyer']],
    ['shop', ['writer', 'builder']],
    ['', ['loose']],
  ])
})

const named = (id: string, gone = false) => ({ session_id: id, name: `the ${id}`, gone })
const opened = (count: number, first: ReturnType<typeof named>[], ...sessions: string[]) =>
  byEvents('a', { watched: { count, first } }, { events: { sessions, project: null, on: ['finished'] } })

it('of those named, the ones not there to pick: gone, or only away', () => {
  const archived = session('old', { name: 'the old one', archived_at: '2027-01-01T00:00:00Z' })
  const w = { ...NOTHING_WATCHED, sessions: ['writer', 'keeper', 'far', 'old', 'lost', ''] }
  const was = opened(2, [named('keeper', true), named('far')], 'keeper', 'far')
  const unseen = (...args: Parameters<typeof unseenOf>) => [...unseenOf(...args)].map(([id, u]) => [id, u.name, u.gone])
  expect(unseen(w, [session('writer'), archived], was)).toEqual([
    ['keeper', 'the keeper', true],
    ['far', 'the far', false], // not in the list, but the hub knows it: its computer is away
    ['old', 'the old one', true],
    ['lost', '', true], // picked just now, and gone since
  ])
  expect(unseen({ ...w, sessions: ['keeper', 'lost'] }, [], was)).toEqual([['keeper', 'the keeper', true], ['lost', '', false]]) // prettier-ignore
  expect(unseen({ ...w, project: 'acme/shop' }, [session('writer')], was)).toEqual([])
})

it('a fourth one, of which the hub says nothing, is not said to be gone', () => {
  const was = opened(4, ['a', 'b', 'c'].map((id) => named(id, true)), 'a', 'b', 'c', 'd') // prettier-ignore
  const w = { ...NOTHING_WATCHED, sessions: ['a', 'd', 'e'] }
  expect([...unseenOf(w, [session('writer')], was)].map(([id, u]) => [id, u.gone])).toEqual([['a', true], ['d', false], ['e', true]]) // prettier-ignore
})

it('what happens is switched one by one and keeps its order', () => {
  expect(toggled(['failed'], 'finished')).toEqual(['finished', 'failed'])
  expect(toggled(['finished', 'failed'], 'failed')).toEqual(['finished'])
})

it('says what is missing, and an empty row beside a picked one is nothing', () => {
  expect(watchProblems(NOTHING_WATCHED)).toEqual({ watched: 'Choose a session.' })
  expect(watchProblems({ sessions: [''], project: 'acme/shop', on: [] })).toEqual({ on: 'Pick what happens.' })
  const two = { ...NOTHING_WATCHED, sessions: ['builder', ''] }
  expect(watchProblems(two)).toEqual({})
  expect(picked(two)).toEqual(['builder'])
})
