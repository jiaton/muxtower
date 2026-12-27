import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it, onTestFinished, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { addDaemon, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useHideSession, useMarkRead, usePinSession, useSendRead, useSessionAutoRead, useSessionNotify } from './use-session-marks'

it('tells the daemon and shows the session read at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/read`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', unread: true } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useMarkRead(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', read: true })
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ read: true }])
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].unread).toBe(false)
})

it('marks read without drawing its caller again as the request starts and ends', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/read`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', unread: true } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  let renders = 0
  const { result } = renderHook(
    () => {
      renders += 1
      return useSendRead()
    },
    { wrapper },
  )
  result.current({ daemonId: daemon.id, sessionId: 's1', read: true })
  await waitFor(() => expect(bodies).toEqual([{ read: true }]))
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].unread).toBe(false)
  await waitFor(() => expect(queryClient.getMutationCache().getAll()[0]?.state.status).toBe('success'))
  expect(renders).toBe(1)
})

it('hides a session on its daemon and in the list at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/hide`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', hidden: false, listing: 'listed' } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useHideSession(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', hidden: true })
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0]).toMatchObject({ hidden: true, listing: 'hidden' })
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ hidden: true }])
})

it('sets which notifications a session sends, on its daemon and in the list at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/s1/notify`, async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json({ id: 's1', notify: 'needs' })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', notify: 'all' } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useSessionNotify(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', level: 'needs' })
  expect(queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].notify).toBe('needs')
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ level: 'needs' }])
})

it('marks a session read automatically, on its daemon and in the list at once', async () => {
  const daemon = addDaemon()
  const bodies: unknown[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/s1/auto-read`, async ({ request }) => {
      bodies.push(await request.json())
      return HttpResponse.json({ id: 's1', auto_read: true, unread: false })
    }),
  )
  const queryClient = new QueryClient()
  queryClient.setQueryData(daemonKey(daemon.id, 'sessions'), [{ id: 's1', auto_read: false, unread: true } as Session])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useSessionAutoRead(), { wrapper })

  result.current.mutate({ daemonId: daemon.id, sessionId: 's1', autoRead: true })
  const listed = queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0]
  expect(listed?.auto_read).toBe(true)
  expect(listed?.unread).toBe(false) // its finished turns no longer count
  await waitFor(() => expect(result.current.isSuccess).toBe(true))
  expect(bodies).toEqual([{ auto_read: true }])
})

/** Two sessions listed, `s1` as `pinned` says; the requests to pin it wait for their answers (`answer`, in turn). */
function pinning(pinned: boolean, token: string | null = 'good') {
  const daemon = addDaemon(token)
  const waiting: ((ok: boolean) => void)[] = []
  server.use(
    http.post(
      `${DAEMON_URL}/v1/sessions/s1/pin`,
      () =>
        new Promise<Response>((done) =>
          waiting.push((ok) => done(ok ? new HttpResponse(null, { status: 204 }) : HttpResponse.json({ detail: 'busy' }, { status: 503 }))),
        ),
    ),
  )
  const client = testClient()
  const key = daemonKey(daemon.id, 'sessions')
  client.setQueryData(key, [
    { id: 's1', pinned, name: 'Plan' },
    { id: 's2', pinned },
  ] as Session[])
  const { result } = renderHook(() => usePinSession(), { wrapper: wrapper(client) })
  const sent = () => client.getMutationCache().getAll()
  return {
    list: () => client.getQueryData<Session[]>(key)!.map((s) => s.pinned),
    name: () => client.getQueryData<Session[]>(key)![0]!.name,
    change: (patch: Partial<Session>) =>
      client.setQueryData<Session[]>(key, (list) => list!.map((s) => (s.id === 's1' ? { ...s, ...patch } : s))),
    pin: (on: boolean) => result.current.mutate({ daemonId: daemon.id, sessionId: 's1', pinned: on }),
    answer: async (n: number, ok: boolean) => {
      await waitFor(() => expect(waiting.length).toBeGreaterThan(n))
      waiting[n]!(ok)
      await waitFor(() => expect(sent()[n]!.state.status).toBe(ok ? 'success' : 'error'))
    },
    /** The list is on screen, and the daemon has both unpinned: how often it is read. */
    listen: () => {
      const queryFn = vi.fn(() => Promise.resolve([{ id: 's1', pinned: false }, { id: 's2', pinned: false }] as Session[])) // prettier-ignore
      onTestFinished(new QueryObserver(client, { queryKey: key, queryFn, staleTime: Infinity }).subscribe(() => {}))
      return () => queryFn.mock.calls.length
    },
    failed: () => waitFor(() => expect(sent().at(-1)!.state.status).toBe('error')),
  }
}

it.each([true, false])('puts a pin back that could not be saved (pinned before: %s), and nothing else of the list', async (before) => {
  const { pin, list, name, change, answer } = pinning(before)
  pin(!before)
  await waitFor(() => expect(list()).toEqual([!before, before]))
  change({ name: 'Renamed meanwhile' })
  await answer(0, false)
  expect(list()).toEqual([before, before])
  expect(name()).toBe('Renamed meanwhile')
})

it('leaves a pin as pressed since when an earlier request fails late', async () => {
  const { pin, list, answer } = pinning(false)
  pin(true)
  pin(false)
  await answer(1, true)
  await answer(0, false)
  expect(list()[0]).toBe(false)
  pin(true)
  pin(false)
  pin(true)
  await answer(4, true)
  await answer(2, false) // it set the same value, but is not the one that counts
  expect(list()[0]).toBe(true)
})

it('leaves a pin that another device changed meanwhile', async () => {
  const { pin, list, change, answer } = pinning(false)
  pin(true)
  await waitFor(() => expect(list()[0]).toBe(true))
  change({ pinned: false })
  await answer(0, false)
  expect(list()[0]).toBe(false)
})

it('puts a pin back that could not even be sent: no token for its daemon', async () => {
  const { pin, list, failed } = pinning(true, null)
  pin(false)
  await failed()
  expect(list()).toEqual([true, true])
})

it('reads the list again once the last request for a session failed: of two that fail the hub’s word is left', async () => {
  const { pin, list, answer, listen } = pinning(false)
  const reads = listen()
  pin(true)
  pin(false)
  await answer(0, false)
  expect(reads()).toBe(0) // the last one is still on its way
  await answer(1, false)
  await waitFor(() => expect(list()[0]).toBe(false))
  expect(reads()).toBe(1)
})
