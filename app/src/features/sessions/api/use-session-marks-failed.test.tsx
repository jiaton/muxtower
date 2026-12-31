import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { addDaemon, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { MarkFailedBanner } from '../components/mark-failed-banner'
import { useMarkFailed } from '../mark-failed-store'
import { useHideSession, useMarkRead, usePinSession, useSendRead, useSessionAutoRead, useSessionNotify } from './use-session-marks'

beforeEach(() => useMarkFailed.setState({ said: null }))

const BEFORE = { id: 's1', name: 'Plan', hidden: false, listing: 'listed', unread: true, notify: 'all', auto_read: false, pinned: false }

function useMarks() {
  const [hide, read, notify, autoRead, pin] = [useHideSession(), useMarkRead(), useSessionNotify(), useSessionAutoRead(), usePinSession()]
  return { hide, read, notify, autoRead, pin, sendRead: useSendRead() }
}

/** A session listed as `BEFORE`, on a daemon that keeps each request until it is answered (`answer`, in turn). */
function marks(token: string | null = 'good') {
  const daemon = addDaemon(token)
  const waiting: ((ok: boolean) => void)[] = []
  const wait = () =>
    new Promise<Response>((done) =>
      waiting.push((ok) => done(ok ? new HttpResponse(null, { status: 204 }) : HttpResponse.json({ detail: 'busy' }, { status: 503 }))),
    )
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/:mark`, wait), http.put(`${DAEMON_URL}/v1/sessions/s1/:mark`, wait))
  const client = testClient()
  const key = daemonKey(daemon.id, 'sessions')
  client.setQueryData(key, [BEFORE as Session])
  const { result } = renderHook(useMarks, { wrapper: wrapper(client) })
  const sent = () => client.getMutationCache().getAll()
  return {
    ids: { daemonId: daemon.id, sessionId: 's1' },
    press: (what: (m: ReturnType<typeof useMarks>) => void) => act(() => what(result.current)),
    now: () => client.getQueryData<Session[]>(key)![0]!,
    change: (patch: Partial<Session>) => client.setQueryData<Session[]>(key, (list) => list!.map((s) => ({ ...s, ...patch }))),
    answer: async (n: number, ok: boolean) => {
      await waitFor(() => expect(waiting.length).toBeGreaterThan(n))
      await act(async () => {
        waiting[n]!(ok)
        await waitFor(() => expect(sent()[n]!.state.status).toBe(ok ? 'success' : 'error'))
      })
    },
    failed: () => waitFor(() => expect(sent().at(-1)!.state.status).toBe('error')),
  }
}

type Ids = { daemonId: string; sessionId: string }
const each: [string, (m: ReturnType<typeof useMarks>, ids: Ids) => void, Partial<Session>][] = [
  ['hidden', (m, ids) => m.hide.mutate({ ...ids, hidden: true }), { hidden: true, listing: 'hidden' }],
  ['read', (m, ids) => m.read.mutate({ ...ids, read: true }), { unread: false }],
  ['notifications', (m, ids) => m.notify.mutate({ ...ids, level: 'needs' }), { notify: 'needs' }],
  ['auto-read', (m, ids) => m.autoRead.mutate({ ...ids, autoRead: true }), { auto_read: true, unread: false }],
  ['pinned', (m, ids) => m.pin.mutate({ ...ids, pinned: true }), { pinned: true }],
]

it.each(each)('puts a mark back that could not be saved, and says so: %s', async (_, press, set) => {
  const m = marks()
  m.press((all) => press(all, m.ids))
  await waitFor(() => expect(m.now()).toMatchObject(set))
  m.change({ name: 'Renamed meanwhile' })
  await m.answer(0, false)
  expect(m.now()).toEqual({ ...BEFORE, name: 'Renamed meanwhile' })
  expect(useMarkFailed.getState().said).toMatch(/^Could not .+: busy$/)
})

it.each(each)('puts back one that could not even be sent, with no token for its daemon: %s', async (_, press) => {
  const m = marks(null)
  m.press((all) => press(all, m.ids))
  await m.failed()
  expect(m.now()).toEqual(BEFORE)
  expect(useMarkFailed.getState().said).toMatch(/not paired/)
})

it('leaves a mark set again since, and one another device changed meanwhile', async () => {
  const m = marks()
  m.press((all) => all.notify.mutate({ ...m.ids, level: 'needs' }))
  m.press((all) => all.notify.mutate({ ...m.ids, level: 'off' }))
  await m.answer(1, true)
  await m.answer(0, false)
  expect(m.now().notify).toBe('off')
  expect(useMarkFailed.getState().said).toBeNull() // what was asked last is saved

  m.press((all) => all.notify.mutate({ ...m.ids, level: 'all' }))
  await waitFor(() => expect(m.now().notify).toBe('all'))
  m.change({ notify: 'needs' })
  await m.answer(2, false)
  expect(m.now().notify).toBe('needs')
})

it('leaves what the open session sends by itself every half minute as it is: neither put back nor said', async () => {
  const m = marks()
  m.press((all) => all.sendRead({ ...m.ids, read: true }))
  await m.answer(0, false)
  expect(m.now().unread).toBe(false) // put back, it would be sent again at once, and again
  expect(useMarkFailed.getState().said).toBeNull()
})

it('says a long name short: the message takes a few lines of a phone, not a quarter of it', async () => {
  const m = marks()
  m.change({ name: 'Move the checkout of the web shop to the new payment service' })
  m.press((all) => all.hide.mutate({ ...m.ids, hidden: true }))
  await m.answer(0, false)
  expect(useMarkFailed.getState().said).toBe('Could not hide Move the checkout of the web…: busy')
})

it('shows what could not be saved until it is dismissed, or another mark is set', async () => {
  render(<MarkFailedBanner />)
  expect(screen.queryByRole('alert')).toBeNull()
  const m = marks()
  m.press((all) => all.hide.mutate({ ...m.ids, hidden: true }))
  await m.answer(0, false)
  expect(screen.getByRole('alert')).toHaveTextContent('Could not hide Plan: busy')
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  expect(screen.queryByRole('alert')).toBeNull()

  m.press((all) => all.hide.mutate({ ...m.ids, hidden: true }))
  await m.answer(1, false)
  expect(screen.getByRole('alert')).toBeVisible()
  m.press((all) => all.hide.mutate({ ...m.ids, hidden: true }))
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  await m.answer(2, true)
  expect(screen.queryByRole('alert')).toBeNull()
})
