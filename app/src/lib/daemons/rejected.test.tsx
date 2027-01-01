import { renderHook, waitFor } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { useDaemonSessions } from '@/features/sessions/api/use-sessions'
import { queryClient } from '@/lib/query'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useStreamStatus } from '@/lib/api/stream-status'
import { useDaemonsStore } from './store'

it('a 401 marks the daemon rejected, and re-pairing clears it', async () => {
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json({ detail: 'nope' }, { status: 401, headers: { 'X-Muxtower-Auth': 'invalid-credentials' } }),
    ),
  )
  const { id } = addDaemon('revoked')
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  renderHook(() => useDaemonSessions(id), { wrapper })
  await waitFor(() => expect(useDaemonsStore.getState().daemons[0].rejected).toBe(true))
  useDaemonsStore.getState().add({ name: 'box', url: DAEMON_URL, token: 'fresh' })
  expect(useDaemonsStore.getState().daemons[0].rejected).toBe(false)
})

it('a 401 from a gate in front does not mark the device revoked', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json({ error: 'password required' }, { status: 401 })))
  const { id } = addDaemon('fine')
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useDaemonSessions(id), { wrapper })
  await waitFor(() => expect(result.current.isError).toBe(true))
  expect(useDaemonsStore.getState().daemons[0].rejected).toBeFalsy()
  expect(useStreamStatus.getState().status[id]).toBe('blocked')
})

it('an answer to the key before says nothing of the new one of the same computer', async () => {
  const { id } = addDaemon('hub')
  const give = (token: string) => useDaemonsStore.getState().setDirect(id, [{ node: 'build-box', url: 'https://build-box.example', token }])
  const direct = () => useDaemonsStore.getState().daemons.find((d) => d.via === id)!
  give('first')
  const asked: (string | null)[] = []
  server.use(
    http.get('https://build-box.example/v1/sessions', ({ request }) => {
      const sent = request.headers.get('Authorization')
      asked.push(sent)
      if (sent === 'Bearer second') return HttpResponse.json([])
      give('second') // replaced while this one is on its way
      return HttpResponse.json({ detail: 'nope' }, { status: 401, headers: { 'X-Muxtower-Auth': 'invalid-credentials' } })
    }),
  )
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useDaemonSessions(direct().id), { wrapper })
  await waitFor(() => expect(result.current.isFetching).toBe(false))
  expect(direct()).toMatchObject({ token: 'second', rejected: false })
  await result.current.refetch()
  expect(asked.at(-1)).toBe('Bearer second')
})
