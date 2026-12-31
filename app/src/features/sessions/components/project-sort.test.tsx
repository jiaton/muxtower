import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { letGoOfDrag } from '@/test/drag'
import { DAEMON_URL, server } from '@/test/server'
import { useProjectOrderState, useSaveProjectOrder } from '../api/use-project-order'
import type { SessionEntry } from '../model/facets'
import { groupEntries } from '../model/query'
import { useListPrefs } from '../store'
import { SessionList } from './session-list'

vi.mock('./session-list-row', () => ({
  SessionListRow: ({ entry }: { entry: SessionEntry }) => <a href={`#${entry.key}`}>{entry.session.name}</a>,
}))

let made = 0
const entry = (id: string, project: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `d1/${id}`,
  daemon: { id: 'd1', name: 'hub', url: DAEMON_URL, token: 't' },
  session: {
    id, name: id, runtime: 'claude-code', cwd: `/home/me/${project}`, project, project_source: 'set', source: 'launched',
    machine: 'build-box', on_host: true, state: 'idle', needs_attention: false,
    created_at: new Date(Date.UTC(2026, 10, 1, 0, made++)).toISOString(), updated_at: '2026-11-05T10:00:00Z', ...over,
  } as Session, // prettier-ignore
})
const sessions = [
  entry('web-1', 'acme/web'),
  entry('api-1', 'acme/api'),
  entry('shop-1', 'acme/shop'),
  entry('loose', 'x', { cwd: '/home/me', project: null }),
]

/** The list grouped by project, its order read from and kept on the (mocked) hub, as the route wires it. */
function Harness({ entries }: { entries: SessionEntry[] }) {
  const { order, answered } = useProjectOrderState()
  const save = useSaveProjectOrder()
  return (
    <SessionList
      groups={groupEntries(entries, 'project', order)}
      foldScope="project"
      ordering={{ stored: order, save: (projects, failed) => save.mutate(projects, { onError: failed }), ready: answered }}
    />
  )
}

let stored: string[] = []
let puts: string[][] = []
beforeEach(() => {
  stored = []
  puts = []
  useListPrefs.setState({ collapsed: [] })
  addDaemon()
  server.use(
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ projects: stored })),
    http.put(`${DAEMON_URL}/v1/project-order`, async ({ request }) => {
      stored = ((await request.json()) as { projects: string[] }).projects
      puts.push(stored)
      return HttpResponse.json({ projects: stored })
    }),
  )
})
afterEach(() => vi.restoreAllMocks())

const headers = () => screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent?.replace(/\d+$/, ''))

/** Drawn, and the hub's order here: from then on projects can be moved. */
async function show(list: ReactNode) {
  const shown = render(list, { wrapper: wrapper() })
  await waitFor(() => expect(screen.queryAllByTitle('Projects can be moved once the hub has sent their order')).toEqual([]))
  return shown
}

/** Each group 100 px tall, stacked in the order drawn (dnd-kit measures them). */
function stack() {
  return vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const groups = [...document.querySelectorAll('section[aria-label]')].filter((s) => !s.parentElement?.closest('section'))
    const i = groups.findIndex((g) => g === this || g.contains(this))
    const top = Math.max(0, i) * 100
    return { left: 0, width: 300, right: 300, top, height: 100, bottom: top + 100, x: 0, y: top, toJSON: () => ({}) } as DOMRect
  })
}

it('shows the projects by name until put in order; Move down and Move up keep the order on the hub', async () => {
  await show(<Harness entries={sessions} />)
  await waitFor(() => expect(headers()).toEqual(['acme/api', 'acme/shop', 'acme/web', 'Other']))
  fireEvent.keyDown(screen.getByRole('button', { name: 'More for acme/api' }), { key: 'Enter' })
  const menu = await screen.findByRole('menu')
  expect(within(menu).getByRole('menuitem', { name: 'Move up' })).toHaveAttribute('aria-disabled', 'true') // first
  fireEvent.click(within(menu).getByRole('menuitem', { name: 'Move down' }))
  await waitFor(() => expect(puts).toEqual([['acme/shop', 'acme/api', 'acme/web']]))
  await waitFor(() => expect(headers()).toEqual(['acme/shop', 'acme/api', 'acme/web', 'Other']))

  fireEvent.keyDown(screen.getByRole('button', { name: 'More for acme/web' }), { key: 'Enter' })
  const again = await screen.findByRole('menu')
  expect(within(again).getByRole('menuitem', { name: 'Move down' })).toHaveAttribute('aria-disabled', 'true') // last
  fireEvent.click(within(again).getByRole('menuitem', { name: 'Move up' }))
  await waitFor(() => expect(puts.at(-1)).toEqual(['acme/shop', 'acme/web', 'acme/api']))
  await waitFor(() => expect(headers()).toEqual(['acme/shop', 'acme/web', 'acme/api', 'Other']))
}, 15_000) // two menus opened: slow on a busy runner

it('only projects are put in order: Other and folder groups have no handle and no menu', async () => {
  await show(<Harness entries={sessions} />)
  await screen.findByRole('button', { name: 'Move acme/api' })
  expect(screen.getAllByRole('button', { name: /^Move / }).map((b) => b.getAttribute('aria-label'))).toEqual([
    'Move acme/api',
    'Move acme/shop',
    'Move acme/web',
  ])
  expect(screen.queryByRole('button', { name: 'More for Other' })).toBeNull()
})

it('a project dragged by its handle with the mouse lands where it is let go, and the drop folds nothing', async () => {
  const rect = stack()
  await show(<Harness entries={sessions} />)
  const handle = await screen.findByRole('button', { name: 'Move acme/api' })
  fireEvent.mouseDown(handle, { button: 0, clientX: 5, clientY: 10 })
  fireEvent.mouseMove(document, { clientX: 5, clientY: 20 }) // past a few pixels: lifted
  fireEvent.mouseMove(document, { clientX: 5, clientY: 160 })
  fireEvent.mouseMove(document, { clientX: 5, clientY: 220 }) // over acme/web
  fireEvent.mouseUp(document, { clientX: 5, clientY: 220 })
  await waitFor(() => expect(puts).toEqual([['acme/shop', 'acme/web', 'acme/api']]), { timeout: 5000 })
  expect(useListPrefs.getState().collapsed).toEqual([])
  rect.mockRestore()
  await letGoOfDrag()
})

it('a click on the handle without moving is no drag, and a header still folds on a click', async () => {
  await show(<Harness entries={sessions} />)
  const handle = await screen.findByRole('button', { name: 'Move acme/api' })
  fireEvent.mouseDown(handle, { button: 0, clientX: 5, clientY: 10 })
  fireEvent.mouseUp(document, { clientX: 6, clientY: 11 })
  expect(document.body.textContent).not.toMatch(/Picked up/)
  fireEvent.click(screen.getByRole('button', { name: /^acme\/api/, expanded: true }))
  expect(useListPrefs.getState().collapsed).toHaveLength(1)
  expect(puts).toEqual([])
})

it('a header folds on a click in a page younger than the drop window: no drop yet swallows no click', async () => {
  vi.spyOn(performance, 'now').mockReturnValue(100) // a page (or a test file) just started
  await show(<Harness entries={sessions} />)
  fireEvent.click(await screen.findByRole('button', { name: /^acme\/api/, expanded: true }))
  expect(useListPrefs.getState().collapsed).toHaveLength(1)
})

it('by keyboard: Space lifts it (announced by name), the arrows move it, Space puts it down and keeps it', async () => {
  const rect = stack()
  await show(<Harness entries={sessions} />)
  const handle = await screen.findByRole('button', { name: 'Move acme/api' })
  expect(handle).toHaveAttribute('aria-roledescription', 'sortable')
  handle.focus()
  fireEvent.keyDown(handle, { code: 'Space', key: ' ' })
  await waitFor(() => expect(document.body.textContent).toMatch(/Picked up acme\/api, project 1 of 3/))
  fireEvent.keyDown(handle, { code: 'ArrowDown', key: 'ArrowDown' })
  await waitFor(() => expect(document.body.textContent).toMatch(/acme\/api moved to place 2 of 3/))
  fireEvent.keyDown(handle, { code: 'Space', key: ' ' })
  await waitFor(() => expect(puts).toEqual([['acme/shop', 'acme/api', 'acme/web']]))
  rect.mockRestore()
})

it('Escape puts a lifted project back unchanged', async () => {
  await show(<Harness entries={sessions} />)
  const handle = await screen.findByRole('button', { name: 'Move acme/web' })
  handle.focus()
  fireEvent.keyDown(handle, { code: 'Space', key: ' ' })
  await waitFor(() => expect(document.body.textContent).toMatch(/Picked up acme\/web/))
  fireEvent.keyDown(handle, { code: 'Escape', key: 'Escape' })
  await waitFor(() => expect(document.body.textContent).toMatch(/acme\/web put back where it was/))
  expect(puts).toEqual([])
})

it('a finger that moves on a header before the hold is a scroll: nothing is lifted', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  try {
    await show(<Harness entries={sessions} />)
    const header = await screen.findByRole('button', { name: /^acme\/api/, expanded: true })
    fireEvent.touchStart(header, { touches: [{ clientX: 50, clientY: 50 }] })
    fireEvent.touchMove(header, { touches: [{ clientX: 50, clientY: 90 }] }) // a swipe up the list
    vi.advanceTimersByTime(600)
    fireEvent.touchEnd(header, { touches: [], changedTouches: [{ clientX: 50, clientY: 90 }] })
    expect(document.body.textContent).not.toMatch(/Picked up/)
    expect(puts).toEqual([])
  } finally {
    vi.useRealTimers()
  }
})

it('a finger held still on a header picks the project up', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const rect = stack()
  try {
    await show(<Harness entries={sessions} />)
    const header = await screen.findByRole('button', { name: /^acme\/api/, expanded: true })
    fireEvent.touchStart(header, { touches: [{ clientX: 50, clientY: 50 }] })
    vi.advanceTimersByTime(400)
    await waitFor(() => expect(document.body.textContent).toMatch(/Picked up acme\/api/))
    fireEvent.touchEnd(header, { touches: [], changedTouches: [{ clientX: 50, clientY: 50 }] })
  } finally {
    rect.mockRestore()
    await letGoOfDrag()
    vi.useRealTimers()
  }
})

it('in a narrowed view (a chip) a project moves past the shown ones alone, the hidden ones kept in place', async () => {
  stored = ['acme/web', 'acme/api', 'acme/shop'] // acme/shop, last, is not shown here
  await show(<Harness entries={sessions.filter((e) => e.session.project !== 'acme/shop')} />)
  await waitFor(() => expect(headers()).toEqual(['acme/web', 'acme/api', 'Other']))
  fireEvent.keyDown(screen.getByRole('button', { name: 'More for acme/web' }), { key: 'Enter' })
  fireEvent.click(within(await screen.findByRole('menu')).getByRole('menuitem', { name: 'Move down' }))
  await waitFor(() => expect(puts).toEqual([['acme/api', 'acme/web', 'acme/shop']])) // acme/shop still last
  await waitFor(() => expect(headers()).toEqual(['acme/api', 'acme/web', 'Other']))
})

it('a view with one project shows its handle disabled, saying why, and still its menu', async () => {
  await show(<Harness entries={[sessions[0]!, sessions[3]!]} />) // acme/web and Other
  const handle = await screen.findByRole('button', { name: 'Move acme/web' })
  expect(handle).toHaveAttribute('aria-disabled', 'true')
  expect(handle).toHaveAttribute('title', expect.stringMatching(/only project shown here/))
  expect(handle).not.toHaveAttribute('aria-roledescription', 'sortable')
  expect(screen.getByRole('button', { name: 'More for acme/web' })).toBeInTheDocument()
})

it('a wheel over a header is left to the list: nothing takes it, nothing is lifted', async () => {
  await show(<Harness entries={sessions} />)
  const header = await screen.findByRole('button', { name: /^acme\/api/, expanded: true })
  for (const [deltaX, deltaY] of [
    [0, 240], // a mouse wheel
    [180, 0], // a trackpad sideways
    [4, -120], // up, drifting sideways
  ])
    expect(fireEvent.wheel(header, { deltaX, deltaY })).toBe(true) // not prevented
  expect(fireEvent.wheel(screen.getByRole('button', { name: 'Move acme/api' }), { deltaY: 120 })).toBe(true)
  expect(document.body.textContent).not.toMatch(/Picked up/)
  expect(puts).toEqual([])
})

it('on a phone the header’s ⋯ is a sheet with the colour picker in it; a pick is kept on the hub', async () => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: true, media: query, addEventListener() {}, removeEventListener() {} }))
  const hues: { project: string; hue: number }[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({ hues: { 'acme/api': 2 } })),
    http.put(`${DAEMON_URL}/v1/project-colours`, async ({ request }) => {
      hues.push((await request.json()) as { project: string; hue: number })
      return HttpResponse.json({ hues: { 'acme/api': 6 } })
    }),
  )
  try {
    await show(<Harness entries={sessions} />)
    fireEvent.keyDown(await screen.findByRole('button', { name: 'More for acme/api' }), { key: 'Enter' })
    const sheet = await screen.findByRole('menu')
    expect(sheet).toHaveAttribute('data-sheet')
    const colour = within(sheet).getByRole('group', { name: 'Colour' })
    await waitFor(() => expect(within(colour).getByRole('menuitemradio', { name: 'Teal' })).toHaveAttribute('aria-checked', 'true'))
    fireEvent.click(within(colour).getByRole('menuitemradio', { name: 'Clay' }))
    await waitFor(() => expect(hues).toEqual([{ project: 'acme/api', hue: 6 }]))
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
  } finally {
    vi.unstubAllGlobals()
  }
})

// The order is saved whole: a project moved before the hub's own is here would replace it with one made from none.
const MOVES: [string, () => Promise<void>][] = [
  [
    'its handle, dragged',
    async () => {
      const handle = screen.getByRole('button', { name: 'Move acme/api' })
      fireEvent.mouseDown(handle, { button: 0, clientX: 5, clientY: 50 })
      fireEvent.mouseMove(document, { clientX: 5, clientY: 60 })
      await act(() => new Promise((r) => setTimeout(r, 20)))
      fireEvent.mouseMove(document, { clientX: 5, clientY: 260 })
      await act(() => new Promise((r) => setTimeout(r, 20)))
      fireEvent.mouseUp(document)
      await letGoOfDrag()
    },
  ],
  [
    'the keyboard',
    async () => {
      const handle = screen.getByRole('button', { name: 'Move acme/api' })
      handle.focus()
      for (const code of ['Space', 'ArrowDown', 'Space']) {
        fireEvent.keyDown(document.activeElement!, { code })
        await act(() => new Promise((r) => setTimeout(r, 20)))
      }
    },
  ],
  [
    'its menu',
    async () => {
      fireEvent.pointerDown(screen.getByRole('button', { name: 'More for acme/api' }), { button: 0, ctrlKey: false })
      fireEvent.click(await screen.findByRole('menuitem', { name: /^Move down/ }))
      await act(() => new Promise((r) => setTimeout(r, 20)))
    },
  ],
]
const UNANSWERED: [string, () => Response | Promise<Response>][] = [
  ['has not answered yet', () => new Promise<never>(() => {})],
  ['cannot answer', () => new HttpResponse(null, { status: 502 })],
  ['is not found by what stands in front of it', () => new HttpResponse('404 page not found', { status: 404 })],
]
describe.each(UNANSWERED)('while the hub %s', (_, answer) => {
  it.each(MOVES)('no project is moved by %s, and nothing is saved', async (_, move) => {
    let asked = 0
    server.use(http.get(`${DAEMON_URL}/v1/project-order`, () => (asked++, answer())))
    render(<Harness entries={sessions} />, { wrapper: wrapper() })
    await waitFor(() => expect(asked).toBeGreaterThan(0))
    await act(() => new Promise((r) => setTimeout(r, 30)))
    stack()
    const before = headers()
    await move()
    expect(puts).toEqual([])
    expect(headers()).toEqual(before)
    const handle = screen.getByRole('button', { name: 'Move acme/api' })
    expect(handle).toHaveAttribute('aria-disabled', 'true')
    expect(handle).toHaveAttribute('title', 'Projects can be moved once the hub has sent their order')
  })
})

it.each(MOVES)('once it has answered, one is moved by %s from the owner’s order', async (_, move) => {
  stored = ['acme/api', 'acme/web', 'acme/shop', 'acme/elsewhere']
  render(<Harness entries={sessions} />, { wrapper: wrapper() })
  await waitFor(() => expect(headers().slice(0, 3)).toEqual(['acme/api', 'acme/web', 'acme/shop']))
  stack()
  await move()
  await waitFor(() => expect(puts).toHaveLength(1))
  expect(puts[0]!.at(-1)).toBe('acme/elsewhere') // what is not shown is not lost
  expect(puts[0]![0]).toBe('acme/web')
})

it('a hub too old to keep an order is no hub that has not answered: a move is asked of it as ever', async () => {
  let asked = 0
  server.use(
    http.get(`${DAEMON_URL}/v1/project-order`, () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 })),
    http.put(`${DAEMON_URL}/v1/project-order`, () => (asked++, HttpResponse.json({ detail: 'Not Found' }, { status: 404 }))),
  )
  render(<Harness entries={sessions} />, { wrapper: wrapper() })
  await waitFor(() => expect(screen.getByRole('button', { name: 'Move acme/api' })).not.toHaveAttribute('aria-disabled', 'true'))
  await MOVES[2]![1]()
  await waitFor(() => expect(asked).toBe(1))
})

it('a project in hand as the hub goes away is put back: nothing is saved', async () => {
  const save = vi.fn()
  const list = (ready: boolean) => (
    <SessionList
      groups={groupEntries(sessions, 'project', [])}
      foldScope="project"
      ordering={{ stored: ready ? ['acme/api', 'acme/shop', 'acme/web', 'acme/elsewhere'] : [], save, ready }}
    />
  )
  const { rerender } = render(list(true), { wrapper: wrapper() })
  stack()
  const drag = async (meanwhile: () => void) => {
    fireEvent.mouseDown(screen.getByRole('button', { name: 'Move acme/api' }), { button: 0, clientX: 5, clientY: 50 })
    fireEvent.mouseMove(document, { clientX: 5, clientY: 60 })
    await waitFor(() => expect(document.body.textContent).toMatch(/Picked up acme\/api/))
    fireEvent.mouseMove(document, { clientX: 5, clientY: 260 })
    await act(() => new Promise((r) => setTimeout(r, 20)))
    meanwhile()
    fireEvent.mouseUp(document)
    await letGoOfDrag()
  }
  await drag(() => rerender(list(false)))
  expect(save).not.toHaveBeenCalled()
  rerender(list(true))
  await drag(() => {})
  expect(save).toHaveBeenCalledOnce() // the same drag, with the hub there
})

// Said by keyboard, step by step: what a screen reader hears of a drop that comes to nothing.
const step = async (code: string) => {
  fireEvent.keyDown(document.activeElement!, { code })
  await act(() => new Promise((r) => setTimeout(r, 20)))
}
const said = () => document.body.textContent

it('says that a project could not be moved when the hub went away with it in hand', async () => {
  stack()
  const save = vi.fn()
  const list = (ready: boolean) => (
    <SessionList groups={groupEntries(sessions, 'project', [])} foldScope="project" ordering={{ stored: [], save, ready }} />
  )
  const { rerender } = render(list(true), { wrapper: wrapper() })
  screen.getByRole('button', { name: 'Move acme/api' }).focus()
  await step('Space')
  await step('ArrowDown')
  rerender(list(false))
  await step('Space')
  expect(said()).toMatch(/acme\/api could not be moved: the hub is away\. Put back\./)
  expect(said()).not.toMatch(/put at place/)
  expect(save).not.toHaveBeenCalled()
})

it('says so too when the hub does not take the new order, and nothing of it once another is moved', async () => {
  stack()
  let away = true
  server.use(
    http.put(`${DAEMON_URL}/v1/project-order`, async ({ request }) => {
      if (away) return new HttpResponse(null, { status: 502 })
      return HttpResponse.json(await request.json())
    }),
  )
  await show(<Harness entries={sessions} />)
  const before = headers()
  screen.getByRole('button', { name: 'Move acme/api' }).focus()
  for (const code of ['Space', 'ArrowDown', 'Space']) await step(code)
  await waitFor(() => expect(said()).toMatch(/acme\/api could not be moved: the hub did not take it\. Put back\./))
  expect(headers()).toEqual(before)

  away = false
  screen.getByRole('button', { name: 'Move acme/api' }).focus()
  for (const code of ['Space', 'ArrowDown', 'Space']) await step(code)
  await waitFor(() => expect(headers()[0]).toBe('acme/shop'))
  expect(said()).not.toMatch(/could not be moved/)
  expect(said()).toMatch(/acme\/api put at place 2 of 3/)
})
