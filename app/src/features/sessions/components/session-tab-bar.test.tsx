import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createStore, useStore } from 'zustand'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import type { SessionEntry } from '../model/facets'
import { makeSessionTab } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'
import { TabStripItem } from '@/components/ui/tab-strip'
import { SessionTabBar } from './session-tab-bar'

// The real one, its draws counted.
vi.mock('@/components/ui/tab-strip', async (original) => {
  const real = await original<typeof import('@/components/ui/tab-strip')>()
  return { ...real, TabStripItem: vi.fn(real.TabStripItem) }
})

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon

function entry(id: string, name: string, over: Partial<Session> = {}): SessionEntry {
  return {
    key: `d1/${id}`,
    daemon,
    session: {
      id,
      name,
      runtime: 'claude-code',
      source: 'launched',
      cwd: '/home/me/acme',
      machine: 'hub',
      state: 'idle',
      needs_attention: false,
      unread: false,
      notify: 'all',
      capabilities: {},
      updated_at: '2026-10-25T10:00:00Z',
      ...over,
    } as Session,
  }
}

async function renderBar(entries: SessionEntry[], initialPath = '/d/d1/s/s1', loading = false, pins?: boolean) {
  const current = createStore(() => ({ entries }))
  const root = createRootRoute()
  const list = createRoute({
    getParentRoute: () => root,
    path: '/',
    component: function List() {
      return <SessionTabBar entries={useStore(current).entries} loading={loading} pins={pins} />
    },
  })
  const page = createRoute({
    getParentRoute: () => root,
    path: '/d/$daemonId/s/$sessionId',
    component: function Page() {
      const { daemonId, sessionId } = page.useParams()
      return <SessionTabBar entries={useStore(current).entries} open={{ daemonId, sessionId }} loading={loading} pins={pins} />
    },
  })
  const router = createRouter({
    routeTree: root.addChildren([list, page]),
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await router.load()
  return { router, rerender: (next: SessionEntry[]) => act(() => current.setState({ entries: next })) }
}

describe('SessionTabBar', () => {
  beforeEach(() => {
    localStorage.clear()
    useSessionTabs.setState({ enabled: true, tabs: [] })
  })

  it('renders nothing when fewer than two tabs are open', async () => {
    await renderBar([])
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()

    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'Only one')] })
    await renderBar([entry('s1', 'Only one')])
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
  })

  it('shows live status icons across runtimes, unread emphasis, and cached names for missing sessions', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'Claude'), makeSessionTab('d1', 's2', 'Codex'), makeSessionTab('d1', 's3', 'Removed')],
    })
    await renderBar([
      entry('s1', 'Claude live', { runtime: 'claude-code', state: 'busy' }),
      entry('s2', 'Codex live', { runtime: 'codex', state: 'idle', unread: true }),
    ])

    const activeLink = await screen.findByRole('link', { name: /Claude live/ })
    expect(activeLink).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('img', { name: 'Working' })).toBeInTheDocument()

    const unreadLink = screen.getByRole('link', { name: /Codex live/ })
    expect(unreadLink.className).toContain('font-semibold')
    expect(screen.getByRole('img', { name: 'Finished, unread' })).toBeInTheDocument()

    expect(screen.getByRole('link', { name: 'Removed' })).toBeInTheDocument()
  })

  it('closes the active tab with × or middle-click, navigates to the adjacent tab, and hides once one tab remains', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two'), makeSessionTab('d1', 's3', 'Three')],
    })
    const { router } = await renderBar([entry('s1', 'One'), entry('s2', 'Two'), entry('s3', 'Three')], '/d/d1/s/s1')

    fireEvent.click(await screen.findByRole('button', { name: 'Close One' }))
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s2', 'd1/s3'])
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s2'))

    const twoTab = (await screen.findByRole('link', { name: /Two/ })).parentElement!
    fireEvent(twoTab, new MouseEvent('auxclick', { bubbles: true, cancelable: true, button: 1 }))
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s3'])
    await vi.waitFor(() => expect(router.state.location.pathname).toBe('/d/d1/s/s3'))
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
  })

  it('closes a tab while no session is open, the last one opened too, and opens no other', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two'), makeSessionTab('d1', 's3', 'Three')],
      activeKey: 'd1/s1',
    })
    const { router } = await renderBar([entry('s1', 'One'), entry('s2', 'Two'), entry('s3', 'Three')], '/')
    fireEvent.click(await screen.findByRole('button', { name: 'Close One' }))
    await router.load()
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s2', 'd1/s3'])
    expect(router.state.location.pathname).toBe('/')
  })

  it('shows a name as plain text whatever it holds, a kept one and a live one', async () => {
    const kept = '<img src=x onerror="alert(1)"> **bold** [link](https://example.test)'
    const live = '<script>alert(2)</script> &lt;b&gt;'
    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'Old'), makeSessionTab('d1', 's2', kept)] })
    await renderBar([entry('s1', live)])
    const bar = await screen.findByRole('navigation', { name: 'Open sessions' })
    expect([...bar.querySelectorAll('[data-tab-id] a')].map((a) => a.textContent)).toEqual([live, kept])
    expect(bar.querySelector('img, script, b, strong')).toBeNull()
    expect(bar.querySelectorAll('a')).toHaveLength(2)
  })

  it('draws again only the tab left and the one opened on a switch, only the tab whose session changed, only the one added', async () => {
    vi.mocked(TabStripItem).mockClear()
    const names = () => vi.mocked(TabStripItem).mock.calls.map(([props]) => props.label)
    useSessionTabs.setState({ enabled: true, tabs: ['s1', 's2', 's3', 's4'].map((id) => makeSessionTab('d1', id, id)) })
    const entries = ['s1', 's2', 's3', 's4'].map((id) => entry(id, id))
    const { router, rerender } = await renderBar(entries)
    await screen.findByRole('link', { name: /s4$/ })
    vi.mocked(TabStripItem).mockClear()
    await act(() => router.navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId: 'd1', sessionId: 's3' } }))
    expect([...new Set(names())].sort()).toEqual(['s1', 's3'])
    vi.mocked(TabStripItem).mockClear()
    rerender(entries.map((e) => (e.key === 'd1/s2' ? entry('s2', 's2', { unread: true }) : { ...e, session: { ...e.session } })))
    expect([...new Set(names())]).toEqual(['s2'])
    vi.mocked(TabStripItem).mockClear()
    act(() => useSessionTabs.setState((was) => ({ tabs: [...was.tabs, makeSessionTab('d1', 's5', 's5')] })))
    expect([...new Set(names())]).toEqual(['s5'])
  })

  it('is links to a screen reader, moved with Space and the arrows, each step said in words', async () => {
    useSessionTabs.setState({ enabled: true, tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two')] })
    await renderBar([entry('s1', 'One'), entry('s2', 'Two')])
    const one = await screen.findByRole('link', { name: /One$/ })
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

  it('after × by a key the focus is on the tab in its place; a mouse’s click moves none', async () => {
    const tabs = ['One', 'Two', 'Three', 'Four'].map((name, i) => makeSessionTab('d1', `s${i + 1}`, name))
    useSessionTabs.setState({ enabled: true, tabs })
    await renderBar(tabs.map((t) => entry(t.sessionId, t.name!)))
    fireEvent.click(await screen.findByRole('button', { name: 'Close Two' }), { detail: 0 })
    expect(screen.getByRole('link', { name: /Three$/ })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Close Four' }), { detail: 0 }) // the last: the one before it
    expect(screen.getByRole('link', { name: /Three$/ })).toHaveFocus()
    act(() => useSessionTabs.setState({ tabs }))
    ;(document.activeElement as HTMLElement).blur()
    fireEvent.click(screen.getByRole('button', { name: 'Close Two' }), { detail: 1 })
    expect(document.body).toHaveFocus()
  })

  it('reorders tabs with Alt+ArrowRight and Alt+ArrowLeft from the keyboard', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [makeSessionTab('d1', 's1', 'One'), makeSessionTab('d1', 's2', 'Two')],
    })
    await renderBar([entry('s1', 'One'), entry('s2', 'Two')], '/d/d1/s/s1')

    const one = await screen.findByRole('link', { name: /One/ })
    fireEvent.keyDown(one, { key: 'ArrowRight', altKey: true })
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s2', 'd1/s1'])

    fireEvent.keyDown(one, { key: 'ArrowLeft', altKey: true })
    expect(useSessionTabs.getState().tabs.map((t) => t.key)).toEqual(['d1/s1', 'd1/s2'])
  })

  it('shows nothing of pins: a tab kept as pinned looks like any other, and alone it brings no bar', async () => {
    const pinned = { ...makeSessionTab('d1', 's1', 'One'), pinned: true }
    useSessionTabs.setState({ enabled: true, tabs: [pinned] })
    await renderBar([entry('s1', 'One')])
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
    act(() => useSessionTabs.setState({ tabs: [pinned, makeSessionTab('d1', 's2', 'Two')] }))
    expect(await screen.findByRole('navigation', { name: 'Open sessions' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /pin tab/i })).toBeNull()
  })

  it('with pins offered, shows a single pinned tab and toggles pin state from the tab button', async () => {
    useSessionTabs.setState({
      enabled: true,
      tabs: [{ ...makeSessionTab('d1', 's1', 'Pinned One'), pinned: true }],
      activeKey: 'd1/s1',
    })
    await renderBar([entry('s1', 'Pinned One')], '/d/d1/s/s1', false, true)

    const unpinBtn = await screen.findByRole('button', { name: 'Unpin tab Pinned One' })
    expect(unpinBtn).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(unpinBtn)
    expect(useSessionTabs.getState().tabs[0]?.pinned).toBeUndefined()
    // Only one unpinned tab left: the tab bar hides automatically.
    expect(screen.queryByRole('navigation', { name: 'Open sessions' })).toBeNull()
  })
})
