import { expect, it } from 'vitest'
import { session } from '../test/hub'
import { NOTHING_WATCHED, picked, toggled, watchable, watchProblems } from './watched'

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
