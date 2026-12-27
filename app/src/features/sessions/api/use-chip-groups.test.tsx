import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { ChipGroup } from '../model/chip-groups'
import { useKeptChipGroups } from './kept-chip-groups'
import { useChipGroupsState, useSaveChipGroups } from './use-chip-groups'

const pinned: ChipGroup = { id: 'g1', name: '📌 Launch', projects: ['acme'], sessions: ['s1'] }

beforeEach(() => useKeptChipGroups.setState({ byDaemon: {} }))

it("keeps the hub's answer, and shows it while the hub restarts", async () => {
  server.use(http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups: [pinned] })))
  const daemon = addDaemon()
  const first = renderHook(() => useChipGroupsState(), { wrapper: wrapper() })
  await waitFor(() => expect(first.result.current).toEqual({ groups: [pinned], known: true, answered: true }))
  expect(useKeptChipGroups.getState().byDaemon[daemon.id]).toEqual([pinned])
  first.unmount()

  // The app opens again while the hub is down: the groups it last gave, at once.
  server.use(http.get(`${DAEMON_URL}/v1/chip-groups`, () => new Promise<never>(() => {})))
  const again = renderHook(() => useChipGroupsState(), { wrapper: wrapper() })
  expect(again.result.current).toEqual({ groups: [pinned], known: true, answered: false })
})

it('is not known before the first answer, so the row shows placeholders rather than no groups', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/chip-groups`, () => new Promise<never>(() => {})))
  addDaemon()
  const { result } = renderHook(() => useChipGroupsState(), { wrapper: wrapper() })
  await new Promise((r) => setTimeout(r, 30))
  expect(result.current).toEqual({ groups: [], known: false, answered: false })
})

it('a daemon too old to keep groups has answered: it has none', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 })))
  addDaemon()
  const { result } = renderHook(() => useChipGroupsState(), { wrapper: wrapper() })
  await waitFor(() => expect(result.current).toEqual({ groups: [], known: true, answered: true }))
})

it('one that is not found by what stands in front of it has not: none are shown, and none may be saved', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/chip-groups`, () => new HttpResponse('404 page not found', { status: 404 })))
  addDaemon()
  const { result } = renderHook(() => useChipGroupsState(), { wrapper: wrapper() })
  await waitFor(() => expect(result.current).toEqual({ groups: [], known: true, answered: false }))
})

it('keeps a change once the hub has taken it, and never one it refused', async () => {
  const daemon = addDaemon()
  const kept = () => useKeptChipGroups.getState().byDaemon[daemon.id]
  const renamed = { ...pinned, name: 'Renamed' }
  let answer: (status: number) => void = () => {}
  server.use(
    http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups: [pinned] })),
    http.put(`${DAEMON_URL}/v1/chip-groups`, async ({ request }) => {
      const body = (await request.json()) as object
      const status = await new Promise<number>((done) => (answer = done))
      return HttpResponse.json(status === 200 ? body : { detail: 'busy' }, { status })
    }),
  )
  const { result } = renderHook(() => ({ state: useChipGroupsState(), save: useSaveChipGroups() }), { wrapper: wrapper() })
  await waitFor(() => expect(kept()).toEqual([pinned]))
  for (const [status, after] of [
    [503, pinned],
    [200, renamed],
  ] as const) {
    result.current.save.mutate([renamed])
    await waitFor(() => expect(result.current.state.groups).toEqual([renamed])) // shown at once
    await new Promise((r) => setTimeout(r, 30))
    expect(kept()).toEqual([pinned])
    answer(status)
    await waitFor(() => expect(result.current.save.isPending).toBe(false))
    await waitFor(() => expect(kept()).toEqual([after]))
    expect(result.current.state.groups).toEqual([after])
  }
})
