import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { createStore, useStore } from 'zustand'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wholeSession } from '@/fixtures/session'
import { addDaemon, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { TabStripItem } from '@/components/ui/tab-strip'
import type { SessionEntry } from '../model/facets'
import { tabsOf } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { SessionTabBar } from './session-tab-bar'

// The real one, its draws counted.
vi.mock('@/components/ui/tab-strip', async (original) => {
  const real = await original<typeof import('@/components/ui/tab-strip')>()
  return { ...real, TabStripItem: vi.fn(real.TabStripItem) }
})

let daemon: Daemon
const entry = (id: string, name: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `${daemon.id}/${id}`,
  daemon,
  session: wholeSession({ id, name, cwd: '/home/me/web', project: 'acme/web', project_source: 'set', pinned: true, ...over }),
})
const four = () => ['One', 'Two', 'Three', 'Four'].map((name, i) => entry(`s${i + 1}`, name))
const keyed = (...ids: string[]) => ids.map((id) => `${daemon.id}/${id}`)

interface Given {
  entries: SessionEntry[]
  loading?: boolean
  projectOrder?: string[]
  orderKnown?: boolean
}
const NONE: string[] = []

async function renderBar(first: Given, path = 's1') {
  const given = createStore<Given>(() => first)
  const root = createRootRoute()
  const page = createRoute({
    getParentRoute: () => root,
    path: '/d/$daemonId/s/$sessionId',
    component: function Page() {
      const { daemonId, sessionId } = page.useParams()
      const { entries, loading, projectOrder = NONE, orderKnown = true } = useStore(given)
      return (
        <SessionTabBar
          entries={entries}
          tabs={tabsOf(entries)}
          open={{ daemonId, sessionId }}
          loading={loading}
          projectOrder={projectOrder}
          orderKnown={orderKnown}
        />
      )
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([page]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemon.id}/s/${path}`] }),
  })
  const Wrapper = wrapper(testClient())
  const { container } = render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await router.load()
  return { router, container, give: (next: Partial<Given>) => act(() => given.setState(next)) }
}
const bar = () => screen.queryByRole('navigation', { name: 'Pinned sessions' })
const shown = () => [...document.querySelectorAll('[data-tab-id]')].map((el) => el.getAttribute('data-tab-id')!.split('/')[1])

beforeEach(() => {
  daemon = addDaemon()
  useSessionTabs.setState({ enabled: true, order: [] })
  server.use(
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: { 'acme/web': 2 } })),
    http.post(`${DAEMON_URL}/v1/sessions/:id/pin`, () => new HttpResponse(null, { status: 204 })),
  )
})

describe('SessionTabBar', () => {
  it('is not there with nothing pinned, and is with one', async () => {
    const { give } = await renderBar({ entries: [entry('s1', 'One', { pinned: false })] })
    expect(bar()).toBeNull()
    give({ entries: [entry('s1', 'One')] })
    expect(bar()).toBeInTheDocument()
  })

  it('says a session’s name, its project in short and in full, and its state', async () => {
    await renderBar({
      entries: [
        entry('s1', 'PM', { state: 'busy' }),
        entry('s2', 'PM', { project: 'acme/api', unread: true }),
        entry('s3', 'Away', { offline: true, project: null, cwd: '/home/me/notes' }),
      ],
    })
    const web = await screen.findByRole('link', { name: /^Working ?PM ?, acme\/web$/ })
    expect(web).toHaveAttribute('aria-current', 'page')
    expect(web).toHaveAttribute('title', 'PM · acme/web')
    await waitFor(() => expect(web.querySelector('[data-hue="2"]')).toHaveTextContent(/^web$/))
    const api = screen.getByRole('link', { name: /^Finished, unread ?PM ?, acme\/api$/ })
    expect(api.querySelector('[data-hue]')).toBeNull() // no colour yet: its name says it
    expect(api).toHaveTextContent(/api$/)
    expect(screen.getByText('Away')).toBeInTheDocument()
  })

  it('shows a name as plain text whatever it holds', async () => {
    const name = '<img src=x onerror="alert(1)"> **bold** [link](https://example.test)'
    await renderBar({ entries: [entry('s1', name)] })
    expect(screen.getByText(name)).toBeInTheDocument()
    expect(bar()!.querySelector('img, b, strong')).toBeNull()
    expect(bar()!.querySelectorAll('a')).toHaveLength(1)
  })

  it('× unpins on the server: the tab goes, the session stays open', async () => {
    const asked: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/:id/pin`, async ({ request, params }) => {
        asked.push(params.id, await request.json())
        return new HttpResponse(null, { status: 204 })
      }),
    )
    const { router } = await renderBar({ entries: four() })
    fireEvent.click(screen.getByRole('button', { name: 'Unpin One' }))
    await waitFor(() => expect(asked).toEqual(['s1', { pinned: false }]))
    expect(router.state.location.pathname).toBe(`/d/${daemon.id}/s/s1`)
  })

  it('leaves a middle click and a click with Ctrl, Cmd or Shift to the browser, and unpins nothing', async () => {
    const { router } = await renderBar({ entries: four() })
    const two = screen.getByRole('link', { name: /Two/ })
    const mine = (type: string, how: MouseEventInit) => !fireEvent(two, new MouseEvent(type, { bubbles: true, cancelable: true, ...how }))
    expect([mine('mousedown', { button: 1 }), mine('auxclick', { button: 1 })]).toEqual([false, false])
    // jsdom has no page to open: only that the click is left alone counts.
    two.addEventListener('click', (e) => (e.stopPropagation(), e.preventDefault()), { once: true })
    for (const how of [{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }]) fireEvent.click(two, how)
    expect(router.state.location.pathname).toBe(`/d/${daemon.id}/s/s1`)
    expect(shown()).toEqual(['s4', 's1', 's3', 's2'])
  })

  it('after × by a key the focus is on the tab in its place; a mouse’s click moves none', async () => {
    const all = four()
    useSessionTabs.setState({ order: keyed('s1', 's2', 's3', 's4') })
    const without = (...ids: string[]) =>
      all.map((e) => (ids.includes(e.session.id) ? { ...e, session: { ...e.session, pinned: false } } : e))
    const { give } = await renderBar({ entries: all })
    fireEvent.click(screen.getByRole('button', { name: 'Unpin Two' }), { detail: 0 })
    give({ entries: without('s2') })
    expect(screen.getByRole('link', { name: /Three/ })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Unpin Four' }), { detail: 0 }) // the last: the one before it
    give({ entries: without('s2', 's4') })
    expect(screen.getByRole('link', { name: /Three/ })).toHaveFocus()
    ;(document.activeElement as HTMLElement).blur()
    fireEvent.click(screen.getByRole('button', { name: 'Unpin One' }), { detail: 1 })
    give({ entries: without('s1', 's2', 's4') })
    expect(document.body).toHaveFocus()
  })

  it('is links to a screen reader, moved with Space and the arrows, each step said in words', async () => {
    await renderBar({ entries: [entry('s1', 'One'), entry('s2', 'Two')] })
    const one = screen.getByRole('link', { name: /One/ })
    expect(one).not.toHaveAttribute('aria-roledescription')
    expect(one).not.toHaveAttribute('aria-pressed')
    await waitFor(() => expect(one).toHaveAccessibleDescription(/To move a tab, press Space/)) // written after the first draw
    one.focus()
    fireEvent.keyDown(one, { code: 'Space', key: ' ' })
    expect(await screen.findByText('Picked up One, tab 1 of 2.')).toBeInTheDocument()
    await act(() => new Promise((done) => setTimeout(done, 20))) // dnd-kit listens for the next key a moment later
    fireEvent.keyDown(document, { code: 'Escape', key: 'Escape' })
    expect(await screen.findByText('Put back where it was.')).toBeInTheDocument()
  })

  it('leaves Alt+← and Alt+→ to the browser: its Back and Forward', async () => {
    await renderBar({ entries: four() })
    const one = screen.getByRole('link', { name: /One/ })
    for (const key of ['ArrowRight', 'ArrowLeft']) expect(fireEvent.keyDown(one, { key, code: key, altKey: true })).toBe(true)
  })

  it('draws again only the tab left and the one opened on a switch, only the tab whose session changed, only the one added', async () => {
    const names = () => [...new Set(vi.mocked(TabStripItem).mock.calls.map(([props]) => props.label))].sort()
    const all = four()
    const { router, give } = await renderBar({ entries: all })
    await waitFor(() => expect(document.querySelectorAll('a > span > [data-hue="2"]')).toHaveLength(4))
    const drawn = async (change: () => unknown) => {
      vi.mocked(TabStripItem).mockClear()
      await act(async () => void (await change()))
      return names()
    }
    const open = () => router.navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId: daemon.id, sessionId: 's3' } } as never)
    expect(await drawn(open)).toEqual(['One', 'Three'])
    const later = all.map((e) => ({ ...e, session: { ...e.session, unread: e.session.id === 's2' } }))
    expect(await drawn(() => give({ entries: later }))).toEqual(['Two'])
    expect(await drawn(() => give({ entries: [...later, entry('s5', 'Five')] }))).toEqual(['Five'])
  })
})

describe('the order it keeps', () => {
  it('is kept only once every session and the owner’s projects are here', async () => {
    const web = entry('web', 'Web')
    const api = entry('api', 'Api', { project: 'acme/api' })
    const { give } = await renderBar({ entries: [api], loading: true, orderKnown: false })
    expect(useSessionTabs.getState().order).toEqual([])
    give({ entries: [api, web], loading: false })
    expect(useSessionTabs.getState().order).toEqual([])
    give({ projectOrder: ['acme/web', 'acme/api'], orderKnown: true })
    expect(useSessionTabs.getState().order).toEqual(keyed('web', 'api'))
    expect(shown()).toEqual(['web', 'api'])
  })

  it('takes no place from a tab whose unpin is on its way: it may come back', async () => {
    useSessionTabs.setState({ order: keyed('s1', 's2', 's3') })
    let answer: ((response: Response) => void) | undefined
    server.use(http.post(`${DAEMON_URL}/v1/sessions/:id/pin`, () => new Promise<Response>((done) => (answer = done))))
    const all = four().slice(0, 3)
    const { give } = await renderBar({ entries: all })
    fireEvent.click(screen.getByRole('button', { name: 'Unpin One' }))
    const without = all.map((e, i) => (i ? e : { ...e, session: { ...e.session, pinned: false } }))
    give({ entries: without })
    expect(shown()).toEqual(['s2', 's3'])
    expect(useSessionTabs.getState().order).toEqual(keyed('s1', 's2', 's3'))
    await waitFor(() => expect(answer).toBeDefined())
    answer!(new HttpResponse(null, { status: 204 }))
    await waitFor(() => expect(useSessionTabs.getState().order).toEqual(keyed('s2', 's3')))
  })

  it('follows a change another window of this browser wrote', () => {
    localStorage.setItem('muxtower.session-tabs', JSON.stringify({ state: { enabled: false, order: ['d/x'] }, version: 1 }))
    window.dispatchEvent(new StorageEvent('storage', { key: 'muxtower.session-tabs' }))
    expect(useSessionTabs.getState()).toMatchObject({ enabled: false, order: ['d/x'] })
  })
})

describe('while the sessions are on their way', () => {
  it('holds the bar’s room where there were tabs, and none where there were not', async () => {
    const { container, give } = await renderBar({ entries: [], loading: true })
    const room = () => container.querySelector('[data-component="session tabs loading"]')
    expect(room()).toBeNull()
    act(() => useSessionTabs.setState({ order: keyed('s1', 's2') }))
    expect(room()?.children).toHaveLength(2)
    give({ entries: four(), loading: false })
    expect(room()).toBeNull()
    expect(shown()).toEqual(['s1', 's2', 's4', 's3'])
  })

  it('holds it once: a hub that does not answer is asked again and again, and moves nothing each time', async () => {
    useSessionTabs.setState({ order: keyed('s1', 's2') })
    const { container, give } = await renderBar({ entries: [], loading: true })
    const room = () => container.querySelector('[data-component="session tabs loading"]')
    expect(room()).not.toBeNull()
    give({ loading: false })
    expect(room()).toBeNull()
    give({ loading: true })
    expect(room()).toBeNull()
    give({ entries: four(), loading: false })
    expect(bar()).toBeInTheDocument()
  })
})
