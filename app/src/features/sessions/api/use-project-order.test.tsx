import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { beforeEach, expect, it } from 'vitest'
import { daemonKey } from '@/lib/query'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useKeptChipGroups } from './kept-chip-groups'
import { useProjectOrder, useProjectOrderState, useSaveProjectOrder } from './use-project-order'

beforeEach(() => useKeptChipGroups.setState({ byDaemon: {}, orders: {} }))

const wrap = (client: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }

it('reads the order from the first daemon (the hub)', async () => {
  addDaemon()
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: ['acme/api', 'acme/web'] })))
  const { result } = renderHook(() => useProjectOrder(), { wrapper: wrap(new QueryClient()) })
  await waitFor(() => expect(result.current).toEqual(['acme/api', 'acme/web']))
})

it('has no order from a daemon too old to keep one', async () => {
  addDaemon()
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => new HttpResponse(null, { status: 404 })))
  const { result } = renderHook(() => useProjectOrder(), { wrapper: wrap(new QueryClient()) })
  await new Promise((r) => setTimeout(r, 20))
  expect(result.current).toEqual([])
})

it('puts the whole order, shown at once, and puts it back when refused', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  let refuse = false
  server.use(
    http.put(`${DAEMON_URL}/v1/project-order`, async ({ request }) => {
      bodies.push(await request.json())
      return refuse ? new HttpResponse(null, { status: 502 }) : HttpResponse.json(bodies.at(-1) as object)
    }),
  )
  const client = new QueryClient()
  const key = daemonKey(daemon.id, 'project-order')
  client.setQueryData(key, ['acme/web', 'acme/api'])
  const { result } = renderHook(() => useSaveProjectOrder(), { wrapper: wrap(client) })

  result.current.mutate(['acme/api', 'acme/web'])
  await waitFor(() => expect(client.getQueryData(key)).toEqual(['acme/api', 'acme/web']))
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ projects: ['acme/api', 'acme/web'] }])

  refuse = true
  result.current.mutate(['acme/web', 'acme/api'])
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(client.getQueryData(key)).toEqual(['acme/api', 'acme/web'])
})

it('shows the order the hub last gave until it answers, not as known, and then the hub’s', async () => {
  const daemon = addDaemon()
  useKeptChipGroups.setState({ orders: { [daemon.id]: ['acme/old', 'acme/web'], other: ['acme/other'] } })
  let answer = () => {}
  const asked = new Promise<void>((done) => (answer = done))
  server.use(
    http.get(`${DAEMON_URL}/v1/project-order`, async () => {
      await asked
      return HttpResponse.json({ projects: ['acme/web', 'acme/api'] }) // changed on another device meanwhile
    }),
  )
  const { result } = renderHook(() => useProjectOrderState(), { wrapper: wrap(new QueryClient()) })
  expect(result.current).toEqual({ order: [], shown: ['acme/old', 'acme/web'], known: false, answered: false })
  answer()
  await waitFor(() =>
    expect(result.current).toEqual({
      order: ['acme/web', 'acme/api'],
      shown: ['acme/web', 'acme/api'],
      known: true,
      answered: true,
    }),
  )
  expect(useKeptChipGroups.getState().orders).toEqual({ [daemon.id]: ['acme/web', 'acme/api'], other: ['acme/other'] })
})

it('takes an order the hub emptied for its answer: the kept one goes', async () => {
  const daemon = addDaemon()
  useKeptChipGroups.setState({ orders: { [daemon.id]: ['acme/old'] } })
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: [] })))
  const { result } = renderHook(() => useProjectOrderState(), { wrapper: wrap(new QueryClient()) })
  await waitFor(() => expect(result.current).toEqual({ order: [], shown: [], known: true, answered: true }))
  expect(useKeptChipGroups.getState().orders[daemon.id]).toEqual([])
})

it('goes on with the kept order while the hub cannot answer', async () => {
  const daemon = addDaemon()
  useKeptChipGroups.setState({ orders: { [daemon.id]: ['acme/web'] } })
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => new HttpResponse(null, { status: 502 })))
  const { result } = renderHook(() => useProjectOrderState(), { wrapper: wrap(new QueryClient()) })
  await waitFor(() => expect(result.current.known).toBe(true))
  expect(result.current).toEqual({ order: [], shown: ['acme/web'], known: true, answered: false })
})

it('is not carried over to another keeper', () => {
  addDaemon()
  useKeptChipGroups.setState({ orders: { other: ['acme/web'] } })
  server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => new Promise<never>(() => {})))
  const { result } = renderHook(() => useProjectOrderState(), { wrapper: wrap(new QueryClient()) })
  expect(result.current.shown).toEqual([])
})

it('keeps the owner’s move once the hub has taken it, and never one it refused', async () => {
  const daemon = addDaemon()
  const kept = () => useKeptChipGroups.getState().orders[daemon.id]
  let answer: (status: number) => void = () => {}
  server.use(
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: ['a', 'b'] })),
    http.put(`${DAEMON_URL}/v1/project-order`, async ({ request }) => {
      const body = (await request.json()) as object
      const status = await new Promise<number>((done) => (answer = done))
      return HttpResponse.json(status === 200 ? body : { detail: 'busy' }, { status })
    }),
  )
  const { result } = renderHook(() => ({ state: useProjectOrderState(), save: useSaveProjectOrder() }), {
    wrapper: wrap(new QueryClient()),
  })
  await waitFor(() => expect(kept()).toEqual(['a', 'b']))
  for (const [status, after] of [
    [503, ['a', 'b']],
    [200, ['b', 'a']],
  ] as const) {
    answer = () => {}
    result.current.save.mutate(['b', 'a'])
    await waitFor(() => expect(result.current.state.shown).toEqual(['b', 'a'])) // shown at once
    await new Promise((r) => setTimeout(r, 30))
    expect(kept()).toEqual(['a', 'b'])
    answer(status)
    await waitFor(() => expect(result.current.save.isPending).toBe(false))
    await waitFor(() => expect(result.current.state.shown).toEqual(after))
    await waitFor(() => expect(kept()).toEqual(after))
  }
})
