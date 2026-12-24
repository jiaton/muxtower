import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { useState } from 'react'
import { beforeEach, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { SessionEntry } from '../model/facets'
import type { SessionQuery } from '../model/query'
import { useNewSessionRequest } from '../store'
import { NewSessionButton } from './new-session-button'
import { NewSessionHost } from './new-session-host'

const SHOP: SessionQuery = { view: 'all', group: 'project', project: 'acme/shop' }
const ALL: SessionQuery = { view: 'all', group: 'project' }

beforeEach(() => useNewSessionRequest.setState({ preset: null, open: false }))

/** The list header's "+" with the app's one dialog for presets; `change` lists other sessions or filters otherwise. */
function show(query: SessionQuery, withSession: boolean) {
  let answer = () => {}
  const held = new Promise<void>((resolve) => (answer = resolve))
  const asked: unknown[] = []
  const teams: unknown[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ token_name: 'phone', daemon_name: 'box', default_folder: '~/projects' })),
    http.get(`${DAEMON_URL}/v1/runtimes`, () =>
      HttpResponse.json([{ name: 'claude-code', binary: 'claude', available: true, headless: false }]),
    ),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      asked.push(await request.json())
      await held
      return HttpResponse.json({ id: 'new1', name: 'new1' })
    }),
    http.put(`${DAEMON_URL}/v1/sessions/new1/team`, async ({ request }) => {
      teams.push(await request.json())
      return HttpResponse.json({})
    }),
  )
  const daemon = addDaemon()
  const session = {
    id: 'a', name: 'a', source: 'launched', machine: 'box', on_host: true, node: null, cwd: '/code/shop',
    project: 'acme/shop', project_auto: false, project_source: 'set', runtime: 'claude-code',
  } as Session // prettier-ignore
  const one = [{ key: `${daemon.id}/a`, daemon, session } as unknown as SessionEntry]
  let change: (query: SessionQuery, withSession: boolean) => void = () => {}
  function Page() {
    const [now, setNow] = useState({ query, entries: withSession ? one : [] })
    change = (query, withSession) => setNow({ query, entries: withSession ? one : [] })
    return (
      <>
        <NewSessionButton {...now} size="sm" />
        <NewSessionHost />
      </>
    )
  }
  const router = createRouter({ routeTree: createRootRoute({ component: Page }), history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return { router, asked, teams, answer: () => answer(), change: (q: SessionQuery, s: boolean) => act(() => change(q, s)) }
}
const plus = (name: string) => screen.findByRole('button', { name })
const first = () => screen.findByRole('textbox', { name: /First message/ })
const pressStart = async () => {
  const start = await screen.findByRole('button', { name: 'Start' })
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
}
const close = async () => {
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
}

it('a session that appears where the list is filtered to leaves the open blank dialog and its text alone', async () => {
  const { change } = show(SHOP, false)
  fireEvent.click(await plus('New session'))
  fireEvent.change(await first(), { target: { value: 'Fix the cart' } })
  change(SHOP, true)
  expect(await first()).toHaveValue('Fix the cart')
  await close()
  expect(await plus('New session in acme/shop')).toHaveFocus()
})

it('a filter chosen while a blank one starts, closed: the session still opens', async () => {
  const { router, asked, answer, change } = show(ALL, true)
  fireEvent.click(await plus('New session'))
  await pressStart()
  await waitFor(() => expect(asked).toHaveLength(1))
  await close()
  change(SHOP, true)
  await plus('New session in acme/shop')
  answer()
  await waitFor(() => expect(router.state.location.pathname).toMatch(/\/s\/new1$/))
})

it('filtered, it opens one filled in, not the blank one', async () => {
  show(SHOP, true)
  fireEvent.click(await plus('New session in acme/shop'))
  expect(await screen.findByText(/Role in acme\/shop/)).toBeInTheDocument()
  expect(screen.getAllByRole('dialog')).toHaveLength(1)
})

it.each([false, true])('a filled one closed while it starts still joins its project and opens (another opened: %s)', async (another) => {
  const { router, asked, teams, answer } = show(SHOP, true)
  fireEvent.click(await plus('New session in acme/shop'))
  await pressStart()
  await waitFor(() => expect(asked).toHaveLength(1))
  await close()
  if (another) {
    fireEvent.click(await plus('New session in acme/shop'))
    fireEvent.change(await first(), { target: { value: 'Next' } })
  }
  answer()
  await waitFor(() => expect(router.state.location.pathname).toMatch(/\/s\/new1$/))
  expect(teams).toEqual([{ project: 'acme/shop', rename_project: false }])
  if (another) expect(await first()).toHaveValue('Next')
})
