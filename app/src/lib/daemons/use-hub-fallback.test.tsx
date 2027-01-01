import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, expect, it, vi } from 'vitest'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useStreamStatus } from '@/lib/api/stream-status'
import { resetResume } from '../resume'
import { DOWN_AFTER_MS, PROBE_EVERY_MS, REFRESH_EVERY_MS, useFallback } from './fallback'
import { markRejected, useDaemonsStore, usePairedDaemons, useRejectedDaemons } from './store'
import { useHubFallback } from './use-hub-fallback'

afterEach(() => useFallback.setState({ down: {} }))

it('a hub taken for down that rejects this device token is asked no more', async () => {
  let asked = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => {
      asked += 1
      return HttpResponse.json({ detail: 'nope' }, { status: 401, headers: { 'X-Muxtower-Auth': 'invalid-credentials' } })
    }),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json({ detail: 'nope' }, { status: 401 })),
  )
  const hub = addDaemon('revoked')
  useDaemonsStore.getState().setDirect(hub.id, [{ node: 'build-box', url: 'https://build-box.example', token: 'direct' }])
  useFallback.getState().setDown(hub.id, true)
  const { unmount } = renderHook(() => useHubFallback())
  await waitFor(() => expect(useDaemonsStore.getState().daemons.find((d) => d.id === hub.id)?.rejected).toBe(true))
  expect(hub.id in useFallback.getState().down).toBe(false)
  unmount()
  expect(asked).toBe(1)
})

it('a key its computer has ended: made new at the next refresh or page load, and never taken for a pairing that is gone', async () => {
  vi.useFakeTimers()
  resetResume()
  let hubUp = true
  let given = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => (hubUp ? HttpResponse.json({}) : HttpResponse.error())),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([{ name: 'build-box', online: true }])),
    http.post(`${DAEMON_URL}/v1/nodes/direct`, () =>
      HttpResponse.json([{ node: 'build-box', url: 'https://build-box.example', token: `key-${++given}` }]),
    ),
  )
  const hub = addDaemon('phone')
  const stream = (status: 'open' | 'offline') => useStreamStatus.setState({ status: { [hub.id]: status } })
  const direct = () => useDaemonsStore.getState().daemons.find((d) => d.via === hub.id)
  const mounted = () =>
    renderHook(() => {
      useHubFallback()
      return { paired: usePairedDaemons().map((d) => d.name), unpaired: useRejectedDaemons().map((d) => d.name) }
    })
  try {
    stream('open')
    let page = mounted()
    await vi.advanceTimersByTimeAsync(100)
    expect(direct()?.token).toBe('key-1')
    // The computer ends key-1. While the hub answers nothing goes there, so nothing shows.
    expect(page.result.current).toEqual({ paired: ['box'], unpaired: [] })

    hubUp = false
    stream('offline')
    await act(() => vi.advanceTimersByTimeAsync(DOWN_AFTER_MS + PROBE_EVERY_MS + 3_000))
    expect(page.result.current.paired).toContain('build-box')
    act(() => markRejected(direct()!.id, 'key-1')) // its 401, as the stream or a query tells it
    expect(page.result.current).toEqual({ paired: ['box'], unpaired: [] }) // missing until the hub is back, no alarm

    hubUp = true
    await act(() => vi.advanceTimersByTimeAsync(PROBE_EVERY_MS + 3_000))
    expect(hub.id in useFallback.getState().down).toBe(false)
    act(() => stream('open'))
    await act(() => vi.advanceTimersByTimeAsync(REFRESH_EVERY_MS))
    expect(direct()).toMatchObject({ token: 'key-2', rejected: false })
    expect(page.result.current).toEqual({ paired: ['box'], unpaired: [] })

    page.unmount()
    page = mounted() // a page load
    await vi.advanceTimersByTimeAsync(100)
    expect(direct()?.token).toBe('key-3')
    page.unmount()
  } finally {
    vi.useRealTimers()
    useStreamStatus.setState({ status: {} })
  }
})

it('a hub’s keys belong to the pairing they were made for: paired anew, they are asked for once more, and once', async () => {
  vi.useFakeTimers()
  resetResume()
  const asked: (string | null)[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/nodes/direct`, ({ request }) => {
      asked.push(request.headers.get('authorization'))
      return HttpResponse.json([{ node: 'build-box', url: 'https://build-box.example', token: `key-${asked.length}` }])
    }),
  )
  const hub = addDaemon('old')
  useStreamStatus.setState({ status: { [hub.id]: 'open' } })
  const page = renderHook(() => useHubFallback())
  try {
    await vi.advanceTimersByTimeAsync(10_000)
    expect(asked).toEqual(['Bearer old'])
    useDaemonsStore.getState().add({ name: 'box', url: DAEMON_URL, token: 'new' })
    for (const status of ['offline', 'open', 'offline', 'open'] as const) {
      useStreamStatus.setState({ status: { [hub.id]: status } })
      await vi.advanceTimersByTimeAsync(4_000)
    }
    expect(asked).toEqual(['Bearer old', 'Bearer new'])
    expect(useDaemonsStore.getState().daemons.find((d) => d.via === hub.id)?.token).toBe('key-2')
  } finally {
    page.unmount()
    vi.useRealTimers()
    useStreamStatus.setState({ status: {} })
  }
})
