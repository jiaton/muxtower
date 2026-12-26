import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { APP_LAYOUT } from '@/features/settings/model/app-layout'
import { CategoryPage } from '@/features/settings/components/category-page'
import { fakeHub } from '@/features/plan-usage/test/hub'
import type { SettingView } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { answered, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { usePalette } from '../store'
import { PaletteHost } from './palette-host'

// Settings in ⌘K: the rows Settings' own search finds, each opening its page at it. Made-up values.
const view = (key: string, over: Partial<SettingView>) =>
  ({ key, label: key, help: '', section: 'S', group: '', kind: 'text', applies: 'now', value: null, default: null,
    source: 'default', pending: false, choices: [], hub_only: false, more: false, hidden: false, switch_off: null, switch_on: null, ...over,
  }) as SettingView // prettier-ignore

const SETTINGS = [
  view('recovery.mode', {
    label: 'Interrupted sessions',
    group: 'sessions.restart',
    kind: 'choice',
    choices: ['ask', 'off'],
    value: 'ask',
  }),
  view('archive.days', { label: 'List archived sessions for (days)', group: 'sessions.archive', kind: 'number', value: 30, more: true }),
  view('concierge.runtime', { label: 'Runs on', group: 'teams.concierge', hidden: true }),
  view('tts.key', { label: 'Cloud key', group: 'voice.read_aloud', value: 'made-up-secret-value' }),
  ...['one', 'two', 'three', 'four', 'five', 'six'].map((n) => view(`many.${n}`, { label: `Quota ${n}`, group: 'advanced.other' })),
]

let asked: number
const reply = (answer: () => Response | Promise<Response>) =>
  server.use(
    http.get(`${DAEMON_URL}/v1/settings`, () => {
      asked += 1
      return answer()
    }),
  )

beforeAll(() => import('@/features/settings/components/found-settings'), 60_000)
beforeEach(() => {
  asked = 0
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  fakeHub({ enabled: false, accounts: [] })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json([
        {
          id: 's1', name: 'Interrupted build', runtime: 'claude-code', source: 'launched', machine: 'box', on_host: true, node: null,
          cwd: '/srv/acme/shop', project: 'acme/shop', project_auto: true, state: 'idle', updated_at: '2026-01-02T03:04:05Z', capabilities: {},
        },
      ]),
    ),
    http.post(`${DAEMON_URL}/v1/search`, () => HttpResponse.json({ hits: [], late: [], off: false })),
  ) // prettier-ignore
  reply(() => HttpResponse.json({ machine: 'box', layout: APP_LAYOUT, settings: SETTINGS }))
})
afterEach(() => {
  act(() => usePalette.getState().setOpen(false))
  vi.unstubAllGlobals()
})

async function show() {
  const root = createRootRoute({ component: undefined })
  const home = createRoute({ getParentRoute: () => root, path: '/', component: () => <PaletteHost /> })
  const category = createRoute({
    getParentRoute: () => root,
    path: '/settings/$category',
    component: () => (
      <>
        <PaletteHost />
        <CategoryPage category={category.useParams().category} focus={(category.useSearch() as { focus?: string }).focus} />
      </>
    ),
  })
  const router = createRouter({ routeTree: root.addChildren([home, category]), history: createMemoryHistory() })
  const client = testClient()
  const Wrapper = wrapper(client)
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await act(() => router.load())
  act(() => usePalette.getState().setOpen(true))
  await answered(client)
  return { router, client }
}
const type = (value: string) => fireEvent.change(screen.getByRole('combobox'), { target: { value } })
const settings = () => {
  const group = screen.queryByRole('group', { name: 'Settings' })
  return group ? within(group).getAllByRole('option').map((o) => o.textContent) : [] // prettier-ignore
}

it('nothing of the settings is shown or asked for while it is closed or nothing is typed', async () => {
  const { client } = await show()
  expect(settings()).toEqual([])
  type('  ')
  await answered(client)
  expect([settings(), asked]).toEqual([[], 0])
  type('archived')
  await waitFor(() => expect(settings()).toHaveLength(1))
  expect(asked).toBe(1)
  type('')
  expect(settings()).toEqual([])
})

it('finds one by its name or a part of it, with where it is, after the sessions and the commands', async () => {
  await show()
  type('interrupted sessions')
  await waitFor(() => expect(settings()).toEqual(['Interrupted sessionsSessions › After a restart']))
  type('interrup')
  await waitFor(() => expect(settings()).toHaveLength(1))
  expect(screen.getAllByRole('option').map((o) => o.getAttribute('aria-label'))).toEqual([
    'Interrupted build',
    'Interrupted sessions, Sessions › After a restart',
  ])
  type('session')
  await waitFor(() => expect(settings().length).toBeGreaterThan(1))
  expect(screen.getAllByRole('group').map((g) => g.getAttribute('aria-label'))).toEqual(['Commands', 'Settings'])
})

it('offers none that is hidden or draws nothing here, no value, five at most, and none for a role or a project', async () => {
  await show()
  type('cloud key')
  await waitFor(() => expect(settings()).toEqual(['Cloud keyVoice › Read aloud']))
  type('made-up-secret')
  await waitFor(() => expect(settings()).toEqual([]))
  type('quota')
  await waitFor(() => expect(settings()).toHaveLength(5))
  for (const none of ['runs on', 'highlight from', 'role:pm', 'project:acme quota']) {
    type(none)
    await waitFor(() => expect(settings()).toEqual([]))
  }
})

it('Enter opens the page at the row, under More too', async () => {
  const { router } = await show()
  type('list archived')
  await waitFor(() => expect(settings()).toHaveLength(1))
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' })
  await waitFor(() => expect(document.querySelector('[data-setting="archive.days"]')).toHaveAttribute('data-focused'))
  expect(router.state.location.pathname).toBe('/settings/sessions')
  expect(screen.queryByRole('combobox', { name: /Go to/ })).toBeNull()
})

it('a hub slow to answer: sessions and commands meanwhile, the highlight stays where it was moved', async () => {
  let answer = () => {}
  const held = new Promise<void>((resolve) => (answer = resolve))
  reply(async () => {
    await held
    return HttpResponse.json({ machine: 'box', layout: APP_LAYOUT, settings: SETTINGS })
  })
  const { client } = await show()
  type('settings: ')
  await waitFor(() => expect(asked).toBe(1))
  type('s')
  const options = screen.getAllByRole('option').map((o) => o.textContent)
  expect(settings()).toEqual([])
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' })
  const marked = screen.getByRole('option', { selected: true }).textContent
  answer()
  await answered(client)
  expect(settings()).toHaveLength(5)
  expect(screen.getByRole('option', { selected: true })).toHaveTextContent(marked!)
  expect(screen.getAllByRole('option').map((o) => o.textContent).slice(0, options.length)).toEqual(options) // prettier-ignore
})

it.each([401, 404, 500])('a hub that answers %s: sessions and commands as they are, no error', async (status) => {
  reply(() => HttpResponse.json({ detail: 'made-up failure' }, { status }))
  const { client } = await show()
  type('interrup')
  expect(await screen.findByRole('option', { name: 'Interrupted build' })).toBeInTheDocument()
  await answered(client)
  expect(asked).toBe(1)
  type('open settings')
  expect(screen.getByRole('option', { name: 'Open Settings' })).toBeInTheDocument()
  expect(document.body).not.toHaveTextContent('made-up failure')
  expect(screen.queryByRole('alert')).toBeNull()
})

it("with no hub paired, this device's own settings only", async () => {
  useDaemonsStore.setState({ daemons: [] })
  await show()
  type('microphone')
  await waitFor(() => expect(settings()).toEqual(['MicrophoneVoice › Live mode']))
  type('dictionary')
  await waitFor(() => expect(settings()).toEqual([]))
  expect(asked).toBe(0)
})
