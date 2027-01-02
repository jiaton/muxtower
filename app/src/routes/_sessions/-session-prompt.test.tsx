import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useSessionViews } from '@/features/sessions/store'
import { useLive } from '@/features/voice/live/engine'
import type { PendingAction, Session } from '@/lib/api/types'
import { daemonKey } from '@/lib/query'
import { promptIdOf } from '@/features/approval/model/prompt-id'
import { promptArmed } from '@/test/prompt-armed'
import { addDaemon, preloadRoute } from '@/test/render'
import { drawRowRequests, routed } from '@/test/row-requests'
import { DAEMON_URL, server } from '@/test/server'
import { QuickApproval } from '@/features/approval/components/quick-approval'
import { SIDEBAR_QUERY, SPLIT_QUERY } from '@/lib/use-media-query'
import { Route as Layout } from '../_sessions'
import { Route } from './d.$daemonId.s.$sessionId'

// The agent's prompt docks in the message box's place, but never over a box in use: one that comes while it
// holds a draft or takes Live's words starts aside, its line over the box; over a focused empty one it opens whole,
// the box kept under it.

vi.mock('@/features/terminal/components/terminal-view', () => ({ TerminalView: () => null }))

beforeAll(() => preloadRoute(Route), 60_000)
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  useLive.setState({ phase: 'off' })
})

const permission: PendingAction = {
  state: 'needs_permission',
  kind: 'tool',
  tool_name: 'Bash',
  detail: 'npm test',
  request_id: 'r1',
  options: [
    { key: '1', label: 'Yes' },
    { key: '2', label: "Yes, and don't ask again for npm commands" },
    { key: '3', label: 'No' },
  ],
}

/** The session's conversation open, idle; `ask` then brings it the prompt, as the hub's stream would. */
function open(name: string, { bare = false, side = false, terminal = false, list = false } = {}) {
  const id = name.replace(/\W+/g, '-') // as it stands in its URLs
  const base = wholeSession({ id, name: 'Tidy the tests', cwd: '/work', state: 'idle' })
  // `bare`: an agent just started, with no conversation yet: only its terminal.
  const idle: Session = {
    ...base,
    capabilities: {
      ...base.capabilities,
      ...(bare ? { screen: true, conversation: false } : {}),
      // `terminal`: with a conversation, its terminal in front; its agent's dialogs pick by number.
      ...(terminal ? { screen: true, conversation: true, digits_pick: true } : {}),
      ...(side ? { side_chat: 'thread' } : {}),
    },
  }
  const approve = vi.fn()
  const typed = vi.fn()
  let now: Session = idle
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([now])),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/project-colours`, () => HttpResponse.json({})),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/read`, () => new HttpResponse(null, { status: 204 })),
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ features: {} })),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/conversation`, () => HttpResponse.json({ session_id: id, latest_seq: 0, items: [] })),
    http.post(
      `${DAEMON_URL}/v1/sessions/${id}/input`,
      async ({ request }) => (typed(await request.json()), new HttpResponse(null, { status: 204 })),
    ),
    http.get(`${DAEMON_URL}/v1/sessions/${id}/side-chat`, () =>
      HttpResponse.json({
        session_id: id,
        messages: [{ id: 'a', role: 'assistant', content: 'Use a queue.', created_at: '2026-11-02T09:00:01Z' }],
      }),
    ),
    http.post(`${DAEMON_URL}/v1/sessions/${id}/approve`, () => (approve(), HttpResponse.json({}))),
  )
  const daemon = addDaemon()
  useSessionViews.getState().setView(`${daemon.id}/${id}`, terminal ? 'terminal' : 'conversation')
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions', component: list ? Layout.options.component : undefined })
  const page = createRoute({ getParentRoute: () => layout, path: 'd/$daemonId/s/$sessionId', component: Route.options.component })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page])]),
    history: createMemoryHistory({ initialEntries: [`/d/${daemon.id}/s/${id}`] }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  )
  const ask = (pending: PendingAction | null = permission, rule: string | null = null, more: Partial<Session> = {}) =>
    act(async () => {
      now = pending ? { ...idle, state: pending.state, needs_attention: true, needs_you: true, pending, matched_rule: rule, ...more } : idle
      client.setQueryData(daemonKey(daemon.id, 'sessions'), [now])
      await new Promise((done) => setTimeout(done)) // its watchers are told a tick later
    })
  const laggingRow = (pending: PendingAction) =>
    render(
      <QueryClientProvider client={client}>
        {routed(() => <QuickApproval daemonId={daemon.id} sessionId={id} pending={pending} />).page}
      </QueryClientProvider>,
    )
  return { ask, approve, typed, laggingRow, client, router }
}

const box = () => screen.getByRole('textbox', { name: 'Message the agent' })
const docked = () => screen.queryByRole('region', { name: 'Needs you' })
const footerOf = (el: HTMLElement) => el.closest('footer')!

it('unused, the box gives way: the prompt docks in its place, and a digit answers it once it has shown', async () => {
  const { ask, approve } = open('calm')
  expect(await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })).toBeInTheDocument()
  await ask()
  expect(docked()).toBeInTheDocument()
  expect(footerOf(box())).toHaveClass('hidden')
  promptArmed()
  fireEvent.keyDown(document.body, { key: '1' })
  await vi.waitFor(() => expect(approve).toHaveBeenCalledTimes(1))
})

describe('opened from the list to review a request', () => {
  const words = 'I have '
  async function aside(name: string) {
    const page = open(name)
    const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
    act(() => field.focus())
    fireEvent.change(field, { target: { value: words } })
    await page.ask()
    expect(docked()).toBeNull()
    const review = (prompt: string, at: number) =>
      act(() => page.router.navigate({ to: '.', replace: true, state: { review: { prompt, at } } } as never))
    return { ...page, review }
  }

  it('it is in front, the draft kept, and nothing has the focus; put aside again, it stays so until the next tap', async () => {
    const { review, approve } = await aside('review')
    await review(promptIdOf(permission), 1)
    expect(docked()).toBeInTheDocument()
    expect(box()).toHaveValue(words)
    expect(within(docked()!).queryAllByRole('button')).not.toContain(document.activeElement)
    fireEvent.click(within(docked()!).getByRole('button', { name: /Reply/ }))
    expect(docked()).toBeNull()
    await review(promptIdOf(permission), 2)
    expect(docked()).toBeInTheDocument()
    expect(approve).not.toHaveBeenCalled()
  })

  it('another one waits by then: the session as it was left', async () => {
    const { review, ask } = await aside('review-gone')
    await review(promptIdOf({ ...permission, request_id: 'r0' }), 1)
    expect(docked()).toBeNull()
    await ask({ ...permission, request_id: 'r2' })
    expect(docked()).toBeNull() // nor is the next one brought to the front by it
  })
})

it('a prompt that comes while the box has the focus and a draft starts aside: the focus stays, a digit stays text', async () => {
  const { ask, approve } = open('typing')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  act(() => field.focus())
  fireEvent.change(field, { target: { value: 'I have ' } })
  await ask()
  expect(docked()).toBeNull()
  expect(screen.getByRole('button', { name: /Back to it/ })).toBeInTheDocument()
  expect(footerOf(box())).not.toHaveClass('hidden')
  expect(box()).toHaveFocus()
  promptArmed()
  fireEvent.keyDown(box(), { key: '2' })
  fireEvent.change(box(), { target: { value: 'I have 2' } })
  fireEvent.keyDown(document.body, { key: '2' }) // nor from the page: no prompt is in front to take it
  expect(box()).toHaveValue('I have 2')
  expect(approve).not.toHaveBeenCalled()
})

it('a draft alone (the box not focused) keeps the box too', async () => {
  const { ask } = open('drafted')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  fireEvent.change(field, { target: { value: 'later: the docs' } })
  act(() => field.blur())
  await ask()
  expect(docked()).toBeNull()
  expect(footerOf(box())).not.toHaveClass('hidden')
})

it('with Live on, the box stays in sight (its chip, what it hears): the prompt starts aside', async () => {
  const { ask } = open('live')
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  act(() => useLive.setState({ phase: 'listening' }))
  await ask()
  expect(docked()).toBeNull()
  expect(screen.getByRole('button', { name: /Back to it/ })).toBeInTheDocument()
  expect(footerOf(box())).not.toHaveClass('hidden')
})

it('the box focused but empty: the prompt opens whole over it, and the box keeps the focus and the digits', async () => {
  const { ask, approve } = open('focused')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  act(() => field.focus())
  await ask()
  expect(docked()).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Back to it/ })).toBeNull()
  expect(footerOf(box())).not.toHaveClass('hidden')
  expect(box()).toHaveFocus()
  promptArmed()
  fireEvent.keyDown(box(), { key: '2' })
  expect(approve).not.toHaveBeenCalled()
  act(() => box().blur()) // the box stays: a tap on an option never finds it moved
  expect(footerOf(box())).not.toHaveClass('hidden')
  fireEvent.click(screen.getByRole('button', { name: 'Yes' }))
  await vi.waitFor(() => expect(approve).toHaveBeenCalledTimes(1))
})

it('"Back to it" brings the prompt over the box, as asked', async () => {
  const { ask } = open('back')
  const field = await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  fireEvent.change(field, { target: { value: 'later' } })
  await ask()
  expect(screen.getByText('· 3 options')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Back to it/ }))
  expect(docked()).toBeInTheDocument()
})

const trust: PendingAction = {
  state: 'needs_trust',
  detail: '/srv/made-up/a-folder-with-a-long-name/shop-api',
  options: [
    { key: '1', label: 'Yes, I trust this folder' },
    { key: '2', label: 'No, exit' },
  ],
}
const code: PendingAction = { state: 'needs_answer', kind: 'dialog', takes_text: true, login: true, options: [] }

it("a side chat's answer put in the box puts the prompt over it aside, unanswered", async () => {
  const { ask, approve, typed } = open('side', { side: true })
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  await ask()
  expect(footerOf(box())).toHaveClass('hidden')
  fireEvent.click(screen.getByRole('button', { name: /^Open side chat/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Send to session' }))
  fireEvent.click(screen.getByRole('button', { name: 'Close side chat' }))
  await vi.waitFor(() => expect(box()).toHaveValue('From side chat:\nUse a queue.'))
  expect(footerOf(box())).not.toHaveClass('hidden')
  expect(docked()).toBeNull()
  expect(screen.getByRole('button', { name: /Back to it/ })).toBeInTheDocument()
  expect(approve).not.toHaveBeenCalled()
  expect(typed).not.toHaveBeenCalled()
})

it.each([
  ['whose options come late', { ...trust, options: [] }, null],
  ['after a text dialog', code, null],
  ['after a login code its rule names', code, 'login-code'],
] as const)('a bar %s shuts the key pad: Enter in the empty box answers nothing', async (_, before, rule) => {
  const { ask, approve, typed } = open(`bare-${rule ?? before.state}`, { bare: true })
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  await ask(before as PendingAction, rule)
  expect(docked()).toBeNull()
  expect(await screen.findByRole('toolbar', { name: 'Keys' }, { timeout: 3000 })).toBeInTheDocument() // the terminal's keys, as ever
  await ask(trust)
  expect(await screen.findByRole('region', { name: 'Needs you' })).toBeInTheDocument()
  expect(screen.queryByRole('toolbar', { name: 'Keys' })).toBeNull()
  act(() => screen.getByRole('textbox', { name: 'Message the agent' }).focus())
  promptArmed()
  for (const key of ['Enter', 'ArrowDown', 'Escape', '1'])
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message the agent' }), { key })
  fireEvent.click(screen.getByRole('button', { name: /^Show keys/ })) // the owner's own doing: it opens, and its keys go
  fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message the agent' }), { key: 'ArrowDown' })
  await vi.waitFor(() => expect(typed.mock.calls.map(([body]) => body.key)).toEqual(['Down']))
  expect(approve).not.toHaveBeenCalled()
  // Gone from the screen for a moment and back: shut again.
  await ask({ ...trust, options: [] })
  await vi.waitFor(() => expect(docked()).toBeNull())
  await ask(trust)
  await screen.findByRole('region', { name: 'Needs you' })
  expect(screen.queryByRole('toolbar', { name: 'Keys' })).toBeNull()
})

it("a trust prompt's bar names the whole folder it asks about", async () => {
  const { ask } = open('bare-path', { bare: true })
  await screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })
  await ask(trust)
  expect(docked()).toHaveTextContent('Trust prompt')
  expect(screen.getByText(trust.detail!)).toHaveClass('break-all')
  expect(screen.getAllByText(/a-folder-with-a-long-name/)).toHaveLength(1) // said once
})

const ownDialog: PendingAction = { ...trust, state: 'needs_answer', kind: 'dialog', detail: 'Select model' }
const pad = () => screen.queryByRole('toolbar', { name: 'Keys' })
const topLine = () => screen.queryByText(/^Needs you: /)
const ready = () => screen.findByRole('textbox', { name: 'Message the agent' }, { timeout: 10_000 })

describe('the terminal in front, with a conversation', () => {
  it.each([
    ['a permission', permission, 'Allow Bash?', 'Yes'],
    ['a trust prompt', trust, 'Trust prompt', 'Yes, I trust this folder'],
    ["one of the agent's own dialogs", ownDialog, 'Select model', 'No, exit'],
  ] as const)('%s is answered in a bar under it, said once, the pad shut', async (name, pending, title, option) => {
    const { ask, approve } = open(`terminal-${name}`, { terminal: true })
    await ready()
    fireEvent.click(screen.getByRole('button', { name: /^Show keys/ }))
    await ask(pending)
    expect(docked()).toHaveTextContent(title)
    expect(topLine()).toBeNull()
    expect(pad()).toBeNull()
    expect(footerOf(box())).not.toHaveClass('hidden')
    fireEvent.click(screen.getByRole('button', { name: option }))
    await vi.waitFor(() => expect(approve).toHaveBeenCalledTimes(1))
  })

  it.each([
    ['a typed answer', code],
    ['a form', { ...permission, options: [], questions: [{ question: 'Which?', multi_select: true, options: [{ label: 'A' }] }] }],
  ] as const)('%s has no bar: the line on top and the pad come at once', async (name, pending) => {
    const { ask } = open(`terminal-${name}`, { terminal: true })
    await ready()
    await ask(pending as unknown as PendingAction)
    expect(docked()).toBeNull()
    expect(topLine()).toBeInTheDocument()
    expect(screen.getByText('Answer here')).toBeInTheDocument()
    expect(pad()).toBeInTheDocument()
  })

  it('options that come a moment late: neither the pad nor the line on top shows before the bar', async () => {
    const { ask } = open('terminal-late', { terminal: true })
    await ready()
    await ask({ ...permission, options: [] })
    expect(pad()).toBeNull()
    expect(topLine()).toBeNull()
    await ask(permission)
    expect(docked()).toBeInTheDocument()
    await act(() => new Promise((done) => setTimeout(done, 1200))) // past the wait: it ended as they came
    expect(pad()).toBeNull()
    expect(topLine()).toBeNull()
  })

  it('options that never come: the pad and the line on top, each prompt with a wait of its own', async () => {
    const { ask } = open('terminal-never', { terminal: true })
    await ready()
    for (const request_id of ['r1', 'r2']) {
      await ask({ ...permission, options: [], request_id })
      expect(topLine()).toBeNull()
      await vi.waitFor(() => expect(topLine()).toBeInTheDocument(), { timeout: 3000 })
      expect(pad()).toBeInTheDocument()
    }
  })

  it('a draft stays in the box, and the box keeps the focus', async () => {
    const { ask, approve, typed } = open('terminal-draft', { terminal: true })
    await ready()
    act(() => box().focus())
    fireEvent.change(box(), { target: { value: 'I have ' } })
    await ask()
    expect(docked()).toBeInTheDocument()
    expect(box()).toHaveFocus()
    expect(box()).toHaveValue('I have ')
    promptArmed()
    fireEvent.keyDown(box(), { key: '1' })
    expect(typed).not.toHaveBeenCalled()
    expect(approve).not.toHaveBeenCalled()
  })

  it('a digit in the empty box still goes to the terminal, the pad shut', async () => {
    const { ask, typed } = open('terminal-digit', { terminal: true })
    await ready()
    await ask()
    fireEvent.keyDown(box(), { key: '1' }) // as it appears: meant for what was there before
    promptArmed()
    for (const key of ['Enter', 'ArrowDown', '2']) fireEvent.keyDown(box(), { key })
    await vi.waitFor(() => expect(typed.mock.calls.map(([body]) => body.key)).toEqual(['2']))
  })

  it.each([
    ['with its options', trust],
    ['with none known', { ...trust, options: [] }],
  ] as const)('a digit never answers a trust prompt %s', async (name, pending) => {
    const { ask, typed } = open(`terminal-trust-${name}`, { terminal: true })
    await ready()
    await ask(pending as PendingAction)
    if (!pending.options?.length) await vi.waitFor(() => expect(pad()).toBeInTheDocument(), { timeout: 3000 })
    promptArmed()
    fireEvent.keyDown(box(), { key: '1' })
    await act(() => new Promise((done) => setTimeout(done, 250)))
    expect(typed).not.toHaveBeenCalled()
  })

  it.each(['Yes', 'Deny'])('no digit goes while %s is on its way, nor once it went; one refused gives them back', async (pressed) => {
    const { ask, typed } = open(`terminal-pick-${pressed}`, { terminal: true })
    let answer: (response: Response) => void = () => {}
    const slow = () => new Promise<Response>((done) => (answer = done))
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/terminal-pick-${pressed}/approve`, slow as never),
      http.post(`${DAEMON_URL}/v1/sessions/terminal-pick-${pressed}/deny`, slow as never),
    )
    await ready()
    await ask()
    promptArmed()
    const digit = () => fireEvent.keyDown(box(), { key: '2' })
    fireEvent.click(screen.getByRole('button', { name: pressed }))
    digit() // at once, then while it is under way
    await act(() => new Promise((done) => setTimeout(done, 250)))
    digit()
    expect(typed).not.toHaveBeenCalled()
    await act(async () => answer(HttpResponse.json({ detail: 'the cursor did not reach it' }, { status: 409 })))
    expect(await screen.findByText(/did not reach it/)).toBeInTheDocument()
    promptArmed()
    digit()
    await vi.waitFor(() => expect(typed).toHaveBeenCalledTimes(1))
    await vi.waitFor(() => expect(screen.getByRole('button', { name: pressed })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: pressed }))
    await act(() => new Promise((done) => setTimeout(done, 250)))
    await act(async () => answer(HttpResponse.json({})))
    await act(() => new Promise((done) => setTimeout(done, 250)))
    digit() // taken, its prompt still on the page
    await act(() => new Promise((done) => setTimeout(done, 250)))
    expect(typed).toHaveBeenCalledTimes(1)
    await ask({ ...permission, request_id: 'r2' }) // the next one's digits are its own
    promptArmed()
    digit()
    await vi.waitFor(() => expect(typed).toHaveBeenCalledTimes(2))
  })
})

describe('while an answer is on its way, wherever it was pressed', () => {
  const wait = (ms = 250) => act(() => new Promise((done) => setTimeout(done, ms)))
  const yes = () => screen.getByRole('button', { name: /Yes$/ })
  const key = (name: string) => (promptArmed(), fireEvent.keyDown(box(), { key: name }))
  /** The session's terminal in front, its answers waiting for `answer`. */
  async function slow(id: string) {
    const page = open(id, { terminal: true })
    let done: (response: Response) => void = () => {}
    const picks = vi.fn()
    const waits = () => (picks(), new Promise<Response>((resolve) => (done = resolve)))
    server.use(http.post(`${DAEMON_URL}/v1/sessions/${id}/approve`, waits as never))
    await ready()
    const sent = () => page.typed.mock.calls.map(([body]) => body.key)
    const taken = () => act(async () => done(HttpResponse.json({})))
    const refused = () => act(async () => done(HttpResponse.json({ detail: 'made-up refusal' }, { status: 409 })))
    return { ...page, picks, sent, taken, refused }
  }

  it.each(['garbage collection', 'a later refusal'])('an accepted prompt still holds digits after %s', async (after) => {
    const page = await slow(after === 'garbage collection' ? 'detached' : 'later-refusal')
    page.client.setMutationDefaults(['daemon'], { gcTime: 1 })
    await page.ask(after === 'garbage collection' ? { ...permission, request_id: null } : permission)
    fireEvent.click(yes())
    await vi.waitFor(() => expect(page.picks).toHaveBeenCalledOnce())
    await page.taken()
    await vi.waitFor(() => expect(yes()).toBeEnabled())
    if (after === 'garbage collection') {
      fireEvent.click(screen.getByRole('radio', { name: /^Conversation/ }))
      // Switching views can keep the keyed card mounted. Its first id remounts it for the same prompt.
      await page.ask(permission)
      await vi.waitFor(() =>
        expect(
          page.client
            .getMutationCache()
            .getAll()
            .filter((m) => m.options.mutationKey?.includes('answer')),
        ).toHaveLength(0),
      )
      fireEvent.click(screen.getByRole('radio', { name: /^Terminal/ }))
    } else {
      fireEvent.click(yes())
      await vi.waitFor(() => expect(page.picks).toHaveBeenCalledTimes(2))
      await page.refused()
      expect(await screen.findByText(/made-up refusal/)).toBeInTheDocument()
    }
    key('2')
    await wait()
    expect(page.sent()).toEqual([])
    await page.ask({ ...permission, request_id: 'b' })
    key('2')
    await vi.waitFor(() => expect(page.sent()).toEqual(['2']))
  })

  it.each(['taken', 'refused'] as const)('a lagging reader cannot clear the active answer: %s', async (end) => {
    const page = await slow('lagging-' + end)
    await page.ask({ ...permission, request_id: 'b' })
    fireEvent.click(yes())
    await vi.waitFor(() => expect(page.picks).toHaveBeenCalledOnce())
    await page[end]()
    await wait(50)
    page.laggingRow({ ...permission, recommended: '1' })
    await wait(50)
    if (end === 'refused') expect(docked()).toHaveTextContent('made-up refusal')
    else {
      key('2')
      await wait()
      expect(page.sent()).toEqual([])
    }
  })

  for (const transition of ['new id', 'asked again'])
    it.each(['taken', 'refused'] as const)('while pending: ' + transition + ', then %s', async (end) => {
      const page = await slow(transition.replace(' ', '-') + end)
      const first = { ...permission, request_id: null }
      await page.ask(first)
      fireEvent.click(yes())
      await vi.waitFor(() => expect(page.picks).toHaveBeenCalledOnce())
      await page.ask(transition === 'new id' ? { ...permission, request_id: 'r9' } : null)
      await page.ask(transition === 'new id' ? { ...permission, request_id: 'r10' } : first)
      expect(yes()).toBeDisabled()
      await page[end]()
      await vi.waitFor(() => expect(yes()).toBeEnabled())
      expect(screen.queryByText(/made-up refusal/)).toBeNull()
      key('2')
      await vi.waitFor(() => expect(page.sent()).toEqual(['2']))
    })

  it('holds the digit even in the success notification before a redraw', async () => {
    const page = await slow('before-draw')
    await page.ask()
    fireEvent.click(yes())
    await vi.waitFor(() => expect(page.picks).toHaveBeenCalledOnce())
    const digit = vi.fn(() => key('2'))
    const stop = page.client.getMutationCache().subscribe((e) => {
      if (e.type === 'updated' && e.action.type === 'success' && e.mutation.options.mutationKey?.includes('answer')) digit()
    })
    await page.taken()
    await wait()
    stop()
    expect(digit).toHaveBeenCalledOnce()
    expect(page.sent()).toEqual([])
  })

  it('the list and page share the current refusal and clear it after another answer or request', async () => {
    await preloadRoute(Layout)
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: [SPLIT_QUERY, SIDEBAR_QUERY].includes(query),
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    server.use(
      http.get(DAEMON_URL + '/v1/project-order', () => HttpResponse.json({ projects: [] })),
      http.get(DAEMON_URL + '/v1/chip-groups', () => HttpResponse.json({ groups: [] })),
      http.get(DAEMON_URL + '/v1/usage', () => HttpResponse.json([])),
    )
    drawRowRequests()
    const page = open('list-page', { terminal: true, list: true })
    server.use(
      http.post(DAEMON_URL + '/v1/sessions/list-page/approve', () => HttpResponse.json({ detail: 'made-up refusal' }, { status: 409 })),
      http.post(DAEMON_URL + '/v1/sessions/list-page/deny', () => HttpResponse.json({})),
    )
    await ready()
    const pending = { ...permission, recommended: '1' }
    await page.ask(pending)
    const row = within(document.querySelector<HTMLElement>('[data-component="session list"]')!)
    fireEvent.click(within(docked()!).getByRole('button', { name: /Yes$/ }))
    await vi.waitFor(() => expect(screen.getAllByText(/made-up refusal/)).toHaveLength(2))
    fireEvent.click(row.getByRole('button', { name: 'Deny' }))
    await vi.waitFor(() => expect(screen.queryAllByText(/made-up refusal/)).toHaveLength(0))
    await vi.waitFor(() => expect(row.getByRole('button', { name: 'Yes' })).toBeEnabled())
    fireEvent.click(row.getByRole('button', { name: 'Yes' }))
    await vi.waitFor(() => expect(screen.getAllByText(/made-up refusal/)).toHaveLength(2))
    await page.ask({ ...pending, request_id: 'r2' })
    expect(screen.queryAllByText(/made-up refusal/)).toHaveLength(0)
  })

  it('pressed in the conversation view: no digit goes in the terminal view', async () => {
    const { ask, picks, sent, refused } = await slow('answer-other-view')
    await ask()
    fireEvent.click(screen.getByRole('radio', { name: /^Conversation/ }))
    fireEvent.click(yes())
    fireEvent.click(yes()) // another tap before React Query tells the view
    await wait(50)
    fireEvent.click(screen.getByRole('radio', { name: /^Terminal/ }))
    await wait(50)
    key('2')
    expect(yes()).toBeDisabled()
    await wait()
    expect(picks).toHaveBeenCalledTimes(1)
    expect(sent()).toEqual([])
    await refused()
    expect(await screen.findByText(/made-up refusal/)).toBeInTheDocument()
    fireEvent.change(box(), { target: { value: '' } })
    key('2')
    await vi.waitFor(() => expect(sent()).toEqual(['2']))
  })

  it("the prompt gets its id meanwhile: no digit, no second pick; taken, it is that prompt's still", async () => {
    const { ask, picks, sent, taken } = await slow('answer-new-id')
    await ask({ ...permission, request_id: null })
    fireEvent.click(yes())
    await wait(50)
    await ask({ ...permission, request_id: 'r9' })
    expect(yes()).toBeDisabled()
    fireEvent.click(yes())
    key('2')
    await wait()
    await taken()
    await wait(50)
    key('2')
    await wait()
    expect(picks).toHaveBeenCalledTimes(1)
    expect(sent()).toEqual([])
    await ask({ ...permission, request_id: 'r10' }) // another one: its digits are its own
    await wait(50)
    fireEvent.change(box(), { target: { value: '' } })
    key('2')
    await vi.waitFor(() => expect(sent()).toEqual(['2']))
  })

  it('its options gone and back meanwhile: no second pick; refused while they were gone, it is said and the digits are back', async () => {
    const { ask, picks, sent, refused } = await slow('answer-options-gone')
    await ask()
    fireEvent.click(yes())
    await wait(50)
    await ask({ ...permission, options: [] })
    await ask()
    expect(yes()).toBeDisabled()
    await ask({ ...permission, options: [] })
    await refused()
    await wait(50)
    await ask()
    expect(screen.getByText(/made-up refusal/)).toBeInTheDocument()
    expect(yes()).toBeEnabled()
    key('2')
    await vi.waitFor(() => expect(sent()).toEqual(['2']))
    expect(picks).toHaveBeenCalledTimes(1)
  })

  it('the same words asked again after one was taken are another prompt', async () => {
    const { ask, sent, taken } = await slow('answer-same-words')
    await ask({ ...permission, request_id: null })
    fireEvent.click(yes())
    await wait(50)
    await ask(null)
    await taken()
    await wait(50)
    await ask({ ...permission, request_id: null })
    key('2')
    await vi.waitFor(() => expect(sent()).toEqual(['2']))
  })

  it.each(['taken', 'refused'] as const)(
    'the pad opened meanwhile sends Escape only, tapped or typed; %s, all its keys again',
    async (end) => {
      const { ask, sent, ...page } = await slow(`answer-pad-${end}`)
      await ask()
      fireEvent.click(yes())
      fireEvent.click(screen.getByRole('button', { name: /^Show keys/ }))
      const tap = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
      key('Enter') // at once, before the page has drawn it
      await wait(50)
      for (const name of ['ArrowDown', 'Enter']) key(name)
      for (const name of ['Down', 'Enter', 'Control C']) expect(screen.getByRole('button', { name })).toBeDisabled()
      tap('Enter')
      await wait()
      expect(sent()).toEqual([])
      key('Escape')
      tap('Escape')
      await vi.waitFor(() => expect(sent()).toEqual(['Escape', 'Escape']))
      await page[end]()
      await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Enter' })).toBeEnabled())
      key('ArrowDown')
      await vi.waitFor(() => expect(sent()).toEqual(['Escape', 'Escape', 'Down']))
    },
  )
})

it.each([
  ['the bar over the terminal', { terminal: true }],
  ['the prompt in the conversation view', {}],
] as const)('a trust prompt that names no folder: %s says it is one, and which folder the session is in', async (name, how) => {
  const { ask } = open(`no-folder-${name}`, how)
  await ready()
  await ask({ ...trust, detail: null })
  expect(docked()).toHaveTextContent('Trust prompt')
  expect(docked()).toHaveTextContent("This session's folder: /work")
  await ask({ ...trust, request_id: 'r2' })
  expect(docked()).toHaveTextContent('Trust prompt')
  expect(docked()).not.toHaveTextContent("This session's folder")
})

it('at a usage limit its agent goes on from by itself, one quiet line; once over and not gone on, the card', async () => {
  const { ask } = open('usage limit')
  const at = new Date(Date.now() + 60_000).toISOString()
  const failed: PendingAction = { state: 'error', detail: 'Limit hit', error: { kind: 'usage_limit', since: at }, resets_at: at }
  const continues = { state: 'waits', by: 'agent', at, unseen: false, holds: true } as const
  await screen.findByRole('heading', { name: 'Tidy the tests' })
  await ask(failed, null, { needs_you: false, continues })
  expect(await screen.findByText(/^Usage limit\. Continues by itself at /)).toBeInTheDocument()
  expect(screen.queryByRole('region', { name: 'Needs you' })).toBeNull()
  expect(screen.queryByText('Limit hit')).toBeNull()
  await ask(failed, null, { continues: { ...continues, state: 'over' } })
  const card = await screen.findByRole('region', { name: 'Needs you' })
  expect(within(card).getByText('The limit is over')).toBeInTheDocument()
  expect(card.querySelector('svg')).toHaveAttribute('aria-label', 'Needs you') // the amber "!", no error's
  expect(within(card).getByRole('button', { name: 'Try again' })).toBeEnabled()
  expect(screen.queryByText(/Continues by itself/)).toBeNull()
})

it('over, and its computer offline: the card shows, as the hub sends such a session, and offers nothing', async () => {
  const { ask } = open('limit offline', { terminal: true })
  const at = new Date(Date.now() - 60_000).toISOString()
  const failed: PendingAction = { state: 'error', detail: 'Limit hit', error: { kind: 'usage_limit', since: at }, resets_at: at }
  const continues = { state: 'over', by: 'agent', at, unseen: true, holds: true } as const
  const none = { screen: false, conversation: false, keys: [], resize: false, terminate: false, rename: false }
  await screen.findByRole('heading', { name: 'Tidy the tests' })
  await ask(failed, null, { needs_attention: false, offline: true, capabilities: none as unknown as Session['capabilities'], continues })
  const card = await screen.findByRole('region', { name: 'Needs you' })
  expect(within(card).getByText('Its computer is offline, so it may have continued or not.')).toBeInTheDocument()
  expect(within(card).queryByRole('button')).toBeNull()
  expect(card.querySelector('svg')).toHaveAttribute('aria-label', 'Needs you')
  expect(screen.queryByRole('textbox')).toBeNull()
})

it('over, with the terminal in front: the line over it has the same mark; a failed turn has an error’s', async () => {
  const { ask } = open('limit terminal', { terminal: true })
  const at = new Date(Date.now() - 60_000).toISOString()
  const failed: PendingAction = { state: 'error', detail: 'Limit hit', error: { kind: 'usage_limit', since: at }, resets_at: at }
  await screen.findByRole('heading', { name: 'Tidy the tests' })
  await ask(failed, null, { continues: { state: 'over', by: 'agent', at, unseen: false, holds: false } })
  await screen.findByText(/Needs you: The limit is over/)
  expect(screen.getByRole('img', { name: 'Needs you', hidden: true })).toHaveClass('lucide-circle-alert')
  await ask(failed)
  await screen.findByText(/Needs you: Usage limit reached/)
  expect(screen.getByRole('img', { name: 'Error', hidden: true })).toHaveClass('lucide-circle-alert')
})

describe('a usage limit muxtower resumes', () => {
  const at = new Date(Date.now() - 60_000).toISOString()
  const failed: PendingAction = { state: 'error', detail: 'Limit hit', error: { kind: 'usage_limit', since: at }, resets_at: at }
  const ours = {
    state: 'blocked',
    by: 'muxtower',
    at,
    unseen: false,
    holds: false,
    why: 'draft',
    taps: ['cancel'],
    failed_since: at,
  } as const
  const card = () => screen.getByRole('region', { name: 'Needs you' })

  it('held up by its terminal: the card opens it, and stays under it with what stands in the way and what can be tapped', async () => {
    const { ask } = open('limit blocked', { terminal: true })
    await screen.findByRole('heading', { name: 'Tidy the tests' })
    fireEvent.click(screen.getByRole('radio', { name: /Conversation/ }))
    await ask(failed, null, { continues: { ...ours, why: 'unseen', taps: [...ours.taps] } })
    expect(card()).toHaveTextContent('The limit is over')
    fireEvent.click(within(card()).getByRole('button', { name: 'Open terminal' }))
    expect(screen.getByRole('radio', { name: /Terminal/ })).toBeChecked()
    expect(card()).toHaveTextContent('input box is not showing')
    expect(within(card()).queryByRole('button', { name: 'Open terminal' })).toBeNull() // it is in front
    expect(within(card()).getByRole('button', { name: 'Don’t continue' })).toBeEnabled()
  })

  it.each(['draft', 'menu'] as const)(
    'held up by what keys alone can end (%s): in its terminal the key pad, and no card over it',
    async (why) => {
      const { ask } = open(`limit keys ${why}`, { terminal: true })
      await screen.findByRole('heading', { name: 'Tidy the tests' })
      fireEvent.click(screen.getByRole('radio', { name: /Conversation/ }))
      await ask(failed, null, { continues: { ...ours, why, taps: [...ours.taps] } })
      expect(within(card()).getByRole('button', { name: 'Don’t continue' })).toBeEnabled()
      fireEvent.click(within(card()).getByRole('button', { name: 'Open terminal' }))
      expect(screen.queryByRole('region', { name: 'Needs you' })).toBeNull()
      expect(screen.getByRole('button', { name: /^Hide keys/ })).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: /Needs you: The limit is over/ })) // back to what can be tapped
      expect(within(card()).getByRole('button', { name: 'Don’t continue' })).toBeEnabled()
    },
  )

  it('its line typed and not sent: from the card to its terminal and the key pad; the box empty again, it is offered anew', async () => {
    const { ask } = open('limit unsent', { terminal: true })
    await screen.findByRole('heading', { name: 'Tidy the tests' })
    fireEvent.click(screen.getByRole('radio', { name: /Conversation/ }))
    await ask(failed, null, { continues: { ...ours, state: 'over', why: 'unsent', taps: [], failed_since: null } })
    expect(card()).toHaveTextContent('typed in the terminal but not sent. Send or clear what is in the input box.')
    fireEvent.click(within(card()).getByRole('button', { name: 'Open terminal' }))
    expect(screen.queryByRole('region', { name: 'Needs you' })).toBeNull()
    expect(screen.getByRole('button', { name: /^Hide keys/ })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: /Conversation/ }))
    await ask(failed, null, { continues: { ...ours, state: 'over', why: null, taps: ['now'] } })
    expect(card()).toHaveTextContent('It has not continued.')
    expect(card()).not.toHaveTextContent('not sent')
    expect(within(card()).getByRole('button', { name: 'Resume now' })).toBeEnabled()
    expect(within(card()).queryByRole('button', { name: 'Open terminal' })).toBeNull()
  })

  it('its line typed and not sent, with a terminal alone: the card says so over it, the keys a tap away', async () => {
    const { ask } = open('limit unsent bare', { bare: true })
    await screen.findByRole('heading', { name: 'Tidy the tests' })
    await ask(failed, null, { continues: { ...ours, state: 'over', why: 'unsent', taps: [], failed_since: null } })
    expect(card()).toHaveTextContent('typed in the terminal but not sent. Send or clear what is in the input box.')
    expect(within(card()).queryByRole('button')).toBeNull() // its terminal is in front, and nothing can be tapped yet
    fireEvent.click(screen.getByRole('button', { name: /^Show keys/ }))
    expect(screen.getByRole('button', { name: 'Control U' })).toBeEnabled()
    await ask(failed, null, { continues: { ...ours, state: 'over', why: null, taps: ['now'] } })
    expect(within(card()).getByRole('button', { name: 'Resume now' })).toBeEnabled()
  })

  it('with a terminal alone, all can be tapped there', async () => {
    const { ask } = open('limit bare', { bare: true })
    await screen.findByRole('heading', { name: 'Tidy the tests' })
    await ask(failed, null, { continues: { ...ours, state: 'offered', why: null, taps: ['now'] } })
    expect(within(card()).getByRole('button', { name: 'Resume now' })).toBeEnabled()
    await ask(failed, null, { continues: { ...ours, taps: [...ours.taps] } }) // no conversation to go back to for it
    expect(within(card()).getByRole('button', { name: 'Don’t continue' })).toBeEnabled()
  })

  it.each([
    ['the conversation', false],
    ['the terminal', true],
  ])(
    'held up by a message of the owner’s: over %s, its own two buttons on the same page as the card that names them',
    async (_, terminal) => {
      const { ask } = open(`limit held ${terminal}`, { terminal })
      await screen.findByRole('heading', { name: 'Tidy the tests' })
      const held = { id: 'h1', kind: 'dialog', delivery: 'owner', late: false, box_unseen: false, text: 'Use the refund date' } as const
      const why = 'held' as const
      await ask(failed, null, { held_inputs: [held], continues: { ...ours, why, taps: [...ours.taps] } })
      expect(card()).toHaveTextContent('Send it, or drop it and the session continues by itself.')
      expect(
        within(card())
          .getAllByRole('button')
          .map((b) => b.textContent),
      ).toEqual(['Don’t continue'])
      expect(screen.getByText('Use the refund date')).toBeVisible()
      expect(screen.getByRole('button', { name: 'Send now' })).toBeEnabled()
      expect(screen.getByRole('button', { name: 'Drop the message: Use the refund date' })).toHaveTextContent(/^Drop$/)
      await ask(failed, null, { held_inputs: [held, { ...held, id: 'h2', text: null }], continues: { ...ours, why, taps: [] } })
      expect(screen.getByRole('button', { name: 'Drop the message' })).toBeEnabled() // pictures alone: no words to say
      expect(screen.getAllByText('Drop')).toHaveLength(2) // each its own
      await ask(failed, null, { held_inputs: [held], continues: null })
      expect(screen.queryByText('Drop')).toBeNull()
      expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled()
    },
  )

  it('a session without a terminal is not sent to one', async () => {
    const { ask } = open('limit no terminal')
    await screen.findByRole('heading', { name: 'Tidy the tests' })
    const { capabilities } = wholeSession({ id: 'x', name: 'x', cwd: '/' })
    const more = {
      capabilities: { ...capabilities, screen: false },
      continues: { ...ours, state: 'not_known' as const, why: null, taps: [] },
    }
    for (const [state, why, then] of [
      ['not_known', null, 'It may have continued.'],
      ['blocked', null, 'It has not continued yet.'],
      ['blocked', 'unseen', 'The terminal’s input box is not showing. It continues once the box is back.'],
    ] as const) {
      await ask(failed, null, { ...more, continues: { ...more.continues, state, why } })
      expect(within(card()).getByText(then)).toBeInTheDocument()
      expect(card()).not.toHaveTextContent('Open the terminal')
    }
    expect(within(card()).queryByRole('button')).toBeNull()
  })
})
