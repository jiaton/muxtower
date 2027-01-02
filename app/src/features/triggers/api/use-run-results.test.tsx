import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { fakeHub } from '../test/hub'
import { at, run } from '../test/timers'
import { useFollowSessions } from './use-follow-sessions'
import { useRunResults } from './use-run-results'

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

const results = (id: string, since: string | null) =>
  renderHook(() => (useFollowSessions(), useRunResults(id, 'builder', since)), { wrapper: wrapper() }).result

/** Runs 1 to 250, a minute apart from 08:00. */
const RUNS = Array.from({ length: 250 }, (_, i) => run(i + 1, at(8, i + 1))).reverse()
function serve(name: string, asked: string[]) {
  server.use(
    http.get(`http://${name}.test/v1/triggers/runs`, ({ request }) => {
      const query = new URL(request.url).searchParams
      asked.push(query.toString())
      const before = Number(query.get('before') ?? Infinity)
      return HttpResponse.json(RUNS.filter((r) => r.id < before).slice(0, Number(query.get('limit'))))
    }),
  )
}

it('by name and number, older ones only as far back as the conversation shows', async () => {
  const hub = fakeHub('box')
  const asked: string[] = []
  serve('box', asked)
  const late = results(hub.id, at(8, 240).toISOString())
  await waitFor(() => expect(late.current.get('check-ci 250')?.result).toBe('nothing_new'))
  expect(asked).toEqual(['session_id=builder&limit=200'])
  const early = results(hub.id, at(8, 2).toISOString())
  await waitFor(() => expect(early.current.get('check-ci 2')?.result).toBe('nothing_new'))
  expect(asked.at(-1)).toBe('session_id=builder&limit=200&before=51')
})

it('asks nothing of a hub without timers, nor where no run is shown', async () => {
  const [old, hub] = [fakeHub('old', { timers: false }), fakeHub('box')]
  const asked: string[] = []
  serve('old', asked)
  serve('box', asked)
  const first = results(old.id, at(8).toISOString())
  const second = results(hub.id, null)
  await waitFor(() => expect(hub.reads()).toBeGreaterThan(0))
  expect([asked, first.current.size, second.current.size]).toEqual([[], 0, 0])
})
