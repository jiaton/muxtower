import { Outlet, RouterProvider, createBrowserHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { create } from 'zustand'
import { openLayers, resetBackStack } from '@/components/ui/back-stack'
import { draftKey, useDrafts } from '@/features/terminal/store'
import { wholeSession } from '@/fixtures/session'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useDaemonSessions } from '../api/use-sessions'
import { LIST_WAIT_MS } from '../api/use-restart-concierge'
import { RestartConciergeDialog } from '../components/restart-concierge'
import { useFollowRestart } from './use-follow-restart'

// The page of the Concierge as it is restarted, in a browser's own history: an open question has an entry of its own in it.

const useAsked = create<{ asked: boolean }>(() => ({ asked: false }))
const one = (id: string, archived = false) =>
  wholeSession({ id, name: id, cwd: '/srv/helper', state: 'idle', archived_at: archived ? '2026-11-04T10:00:00Z' : null })

beforeEach(() => {
  useAsked.setState({ asked: false })
  useDrafts.setState({ drafts: {}, quotes: {} })
})
afterEach(() => {
  resetBackStack()
  window.history.replaceState(null, '', '/')
})

/** The list, then the page of `old` opened from it, and the question asked there. The restart is answered when told to;
 *  `list`: what reading the list after it does. */
async function start({ list: after = 'answers' }: { list?: 'answers' | 'fails' | 'hangs' } = {}) {
  const daemon = addDaemon()
  let sessions = [one('old'), one('other')]
  let restarted = false
  let answer = () => {}
  const held = new Promise<void>((done) => (answer = done))
  const sent: unknown[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, async () => {
      if (restarted && after === 'hangs') await delay('infinite')
      return restarted && after === 'fails' ? HttpResponse.json({ detail: 'not now' }, { status: 503 }) : HttpResponse.json(sessions)
    }),
    http.post(`${DAEMON_URL}/v1/concierge/restart`, async ({ request }) => {
      sent.push(await request.json())
      await held
      sessions = [one('old', true), one('new'), one('other')]
      restarted = true
      return HttpResponse.json({ session_id: 'new' })
    }),
  )
  function Page() {
    const { daemonId, sessionId } = page.useParams()
    useFollowRestart(daemonId, sessionId)
    return <h1>{sessionId}</h1>
  }
  function Root() {
    useDaemonSessions(daemon.id)
    const { asked } = useAsked()
    return (
      <>
        <Outlet />
        {asked ? <RestartConciergeDialog daemonId={daemon.id} sessionId="old" onClose={() => useAsked.setState({ asked: false })} /> : null}
      </>
    )
  }
  const root = createRootRoute({ component: Root })
  const list = createRoute({ getParentRoute: () => root, path: '/', component: () => <h1>The list</h1> })
  const page = createRoute({ getParentRoute: () => root, path: 'd/$daemonId/s/$sessionId', component: Page })
  const router = createRouter({ routeTree: root.addChildren([list, page]), history: createBrowserHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router as never} />
    </Wrapper>,
  )
  const at = (title: string) => screen.findByRole('heading', { name: title, hidden: true })
  const go = (id: string) => act(() => router.navigate({ to: `/d/${daemon.id}/s/${id}` } as never))
  await at('The list')
  await go('old')
  await at('old')
  act(() => useAsked.setState({ asked: true }))
  const ask = await screen.findByRole('alertdialog')
  fireEvent.click(within(ask).getByRole('button', { name: 'Restart' }))
  await waitFor(() => expect(sent).toEqual([{ session_id: 'old' }]))
  return { at, go, sent, answer: () => act(async () => answer()), key: (id: string) => draftKey(daemon.id, id) }
}
/** Long enough for an entry to be taken back, and for a step that must not come. */
const settle = () => act(() => new Promise((done) => setTimeout(done, 300)))

it('goes on with the new one, in place of the old: Back leads to where the owner came from', async () => {
  const p = await start()
  await p.answer()
  await p.at('new')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  await settle()
  act(() => window.history.back())
  await p.at('The list')
})

it('the row it was asked from gone before the answer: still goes on with the new one', async () => {
  const p = await start()
  act(() => useAsked.setState({ asked: false })) // the question went with it
  await p.answer()
  await p.at('new')
})

it('the list cannot be read after it: the question closes without an error, the list shows, and nothing is restarted twice', async () => {
  const p = await start({ list: 'fails' })
  await p.answer()
  await p.at('The list')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(screen.queryByText(/not now/)).toBeNull()
  await settle()
  expect(p.sent).toHaveLength(1)
})

it('the list never answers after it: the question waits for it only so long, then the list shows', async () => {
  const p = await start({ list: 'hangs' })
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true })
  try {
    await p.answer()
    await settle()
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(LIST_WAIT_MS))
    await p.at('The list')
    expect(screen.queryByRole('alertdialog')).toBeNull()
  } finally {
    vi.useRealTimers()
  }
})

it('another session opened meanwhile: stays there', async () => {
  const p = await start()
  act(() => useAsked.setState({ asked: false }))
  await p.go('other')
  await p.at('other')
  await p.answer()
  await waitFor(() => expect(openLayers()).toBe(0))
  await settle()
  await p.at('other')
})

it('what was typed and not sent goes along, and the old one keeps its own', async () => {
  const p = await start()
  useDrafts.getState().setDraft(p.key('old'), 'Ask about the release')
  await p.answer()
  await p.at('new')
  expect(useDrafts.getState().drafts).toEqual({ [p.key('old')]: 'Ask about the release', [p.key('new')]: 'Ask about the release' })
})

it('text already in the new one’s box stays', async () => {
  const p = await start()
  useDrafts.getState().setDraft(p.key('old'), 'Ask about the release')
  useDrafts.getState().setDraft(p.key('new'), 'Something else')
  await p.answer()
  await p.at('new')
  expect(useDrafts.getState().drafts).toEqual({ [p.key('old')]: 'Ask about the release', [p.key('new')]: 'Something else' })
})
