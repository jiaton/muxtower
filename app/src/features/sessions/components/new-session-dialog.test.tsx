import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeAll, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { AccountInfo, NodeInfo } from '@/lib/api/types'
import { addDaemon, answered, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { NewSessionDialog, type NewSessionPreset } from './new-session-dialog'

/** The dialog open on a daemon whose default folder is ~/projects; what Start sends is collected. */
function show(
  preset?: (daemonId: string) => NewSessionPreset,
  accounts?: AccountInfo[],
  nodes: Partial<NodeInfo>[] = [],
  me: Record<string, unknown> = {},
  runtimes: Record<string, unknown>[] = [{ name: 'claude-code', binary: 'claude', available: true, headless: false }],
) {
  const sent: Record<string, unknown>[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () =>
      HttpResponse.json({ token_name: 'phone', daemon_name: 'box', default_folder: '~/projects', accounts, ...me }),
    ),
    http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json(runtimes)),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json(nodes)),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/folders`, () => HttpResponse.json({ folders: [] })),
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({ id: 'new1', name: 'new1' })
    }),
  )
  const daemon = addDaemon()
  const root = createRootRoute({ component: () => <NewSessionDialog open preset={preset?.(daemon.id)} trigger={<span />} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return sent
}

it('starts with an empty folder, the default shown in its place, and starts there when left empty', async () => {
  const sent = show()
  const folder = await screen.findByRole('combobox')
  await waitFor(() => expect(folder).toHaveAttribute('placeholder', 'Default: ~/projects'))
  expect(folder).toHaveValue('')
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: null, runtime: 'claude-code', prompt: null })
  expect(sent[0]).not.toHaveProperty('account_id')
})

it('a preset fills the folder; the first message is focused, and Enter starts it there with it', async () => {
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code/shop' }))
  const folder = await screen.findByRole('combobox')
  expect(folder).toHaveValue('/home/me/code/shop')
  const first = screen.getByRole('textbox', { name: /First message/ })
  expect(first).toHaveFocus()
  expect(screen.queryByText(/Role in/)).toBeNull() // no project: nothing to join
  fireEvent.change(first, { target: { value: 'Fix the flaky test' } })
  fireEvent.keyDown(first, { key: 'Enter', shiftKey: true }) // a new line, not a start
  expect(sent).toHaveLength(0)
  fireEvent.keyDown(first, { key: 'Enter' })
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '/home/me/code/shop', prompt: 'Fix the flaky test' })
})

it("started from a session, the new one is set to that session's project when it was set", async () => {
  const teams: Record<string, unknown>[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/new1/team`, async ({ request }) => {
      teams.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({})
    }),
  )
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code/shop', project: 'acme/shop', setProject: true }))
  expect(await screen.findByText(/Role in acme\/shop/)).toBeInTheDocument()
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  await waitFor(() => expect(teams).toHaveLength(1))
  expect(sent).toHaveLength(1)
  expect(teams[0]).toEqual({ project: 'acme/shop', rename_project: false })
})

it('started from a session whose project was worked out: no project is set on it', async () => {
  const teams: Record<string, unknown>[] = []
  server.use(
    http.put(`${DAEMON_URL}/v1/sessions/new1/team`, async ({ request }) => {
      teams.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({})
    }),
  )
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code/shop', project: 'acme/shop' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  await new Promise((r) => setTimeout(r, 50))
  expect(teams).toEqual([]) // it works out its own project: the same, from git, and a folder stays a folder
})

it('from a session working deeper than it started: both folders, where it works now first and picked', async () => {
  const places = [
    { label: 'Where it works now' as const, cwd: '/home/me/workspace/launch-plan' },
    { label: 'Where it started' as const, cwd: '/home/me/workspace' },
  ]
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: places[0]!.cwd, places }))
  const now = await screen.findByRole('button', { name: 'Where it works now: …/launch-plan' })
  const started = screen.getByRole('button', { name: 'Where it started: …/workspace' })
  expect(now.compareDocumentPosition(started) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(now).toHaveAttribute('aria-pressed', 'true')
  expect(started).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByRole('combobox')).toHaveValue('/home/me/workspace/launch-plan')
  fireEvent.click(started)
  expect(screen.getByRole('combobox')).toHaveValue('/home/me/workspace')
  expect(started).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '/home/me/workspace' })
})

it('one folder: no choice to make, as before', async () => {
  show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/workspace' }))
  expect(await screen.findByRole('combobox')).toHaveValue('/home/me/workspace')
  expect(screen.queryByRole('button', { name: /Where it/ })).toBeNull()
})

it('submits the configured account ID independently of the working folder', async () => {
  const sent = show(undefined, [{ id: 'work', runtime: 'claude-code', label: 'Work account' }])
  const account = await screen.findByRole('button', { name: 'Work account' })
  const folder = screen.getByRole('combobox')
  fireEvent.change(folder, { target: { value: '/srv/project' } })
  fireEvent.click(account)
  expect(account).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ cwd: '/srv/project', account_id: 'work' })
})

it('does not send an account selection to an older node', async () => {
  const sent = show(
    undefined,
    [{ id: 'work', runtime: 'claude-code', label: 'Work account' }],
    [
      {
        name: 'build-box',
        online: true,
        default_folder: '/srv',
        runtimes: [
          {
            name: 'claude-code',
            label: 'Claude Code',
            binary: 'claude',
            available: true,
            has_hooks: true,
            first_images: false,
            first_images_headless: false,
            headless: false,
            default_mode: 'agent',
            supports_model: false,
          },
        ],
      },
    ],
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Work account' }))
  fireEvent.click(await screen.findByRole('button', { name: 'build-box' }))
  expect(screen.queryByRole('group', { name: 'Account' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ node: 'build-box' })
  expect(sent[0]).not.toHaveProperty('account_id')
})

it('an agent that exits as it starts is an error, with what it said, line by line: never Started', async () => {
  show((daemonId) => ({ daemonId, node: null, cwd: '/srv/acme/plan-the-launch' }))
  const said =
    "claude exited as it started:\nClaude Code didn't start because this folder isn't trusted.\n" +
    'Run claude again and choose Yes, or run it in another folder.'
  server.use(http.post(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json({ detail: said }, { status: 409 })))
  const start = await screen.findByRole('button', { name: 'Start' })
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
  const error = await screen.findByRole('alert')
  expect(error).toHaveTextContent("Claude Code didn't start because this folder isn't trusted.")
  expect(error.querySelector('p')?.textContent).toBe(said) // its lines kept apart (pre-line), not run together
  expect(screen.getByRole('dialog')).toBeInTheDocument() // still open: nothing started
})

/** The dialog as the list's header has it: closed, and mounted all along. */
function showClosed() {
  show()
  cleanup()
  const root = createRootRoute({ component: () => <NewSessionDialog trigger={<button type="button">New</button>} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  return router
}
const pressStart = async () => {
  const start = await screen.findByRole('button', { name: 'Start' })
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
}
const close = async () => {
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
}

it('opened again after a start that failed, it no longer says so', async () => {
  showClosed()
  server.use(http.post(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json({ detail: 'not a directory' }, { status: 422 })))
  fireEvent.click(await screen.findByRole('button', { name: 'New' }))
  await pressStart()
  expect(await screen.findByRole('alert')).toHaveTextContent('not a directory')
  await close()
  fireEvent.click(screen.getByRole('button', { name: 'New' }))
  expect(await screen.findByRole('button', { name: 'Start' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})

it('closed while a session starts, it still opens that session', async () => {
  const router = showClosed()
  let answer = () => {}
  const held = new Promise<void>((resolve) => (answer = resolve))
  let asked = false
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions`, async () => {
      asked = true
      await held
      return HttpResponse.json({ id: 'new1', name: 'new1' })
    }),
  )
  fireEvent.click(await screen.findByRole('button', { name: 'New' }))
  await pressStart()
  await waitFor(() => expect(asked).toBe(true))
  await close()
  answer()
  await waitFor(() => expect(router.state.location.pathname).toMatch(/\/s\/new1$/))
})

it('opens the configured account login on the node that refused the launch', async () => {
  const account: AccountInfo = { id: 'work', runtime: 'claude-code', label: 'Work' }
  show(
    (daemonId) => ({ daemonId, node: 'build-box', cwd: '/projects/shop' }),
    [],
    [
      {
        name: 'build-box',
        online: true,
        accounts: [account],
        runtimes: [
          {
            name: 'claude-code',
            label: 'Claude Code',
            binary: 'claude',
            available: true,
            headless: false,
            has_hooks: true,
            first_images: false,
            first_images_headless: false,
            default_mode: 'default',
            supports_model: false,
          },
        ],
      },
    ],
  )
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json(
        {
          detail: 'The login has expired.',
          code: 'agent_login_expired',
          login: { account_id: 'work', runtime: 'claude-code', machine: 'worker', login_command: 'claude auth login' },
        },
        { status: 409 },
      ),
    ),
    http.post(`${DAEMON_URL}/v1/accounts/claude-code/work/login`, ({ request }) => {
      expect(new URL(request.url).searchParams.get('node')).toBe('build-box')
      return HttpResponse.json({ id: 'attempt' })
    }),
    http.get(`${DAEMON_URL}/v1/accounts/claude-code/work/login/attempt`, () => HttpResponse.json({ screen: 'Waiting for sign-in' })),
  )
  const start = await screen.findByRole('button', { name: 'Start' })
  await waitFor(() => expect(start).toBeEnabled())
  fireEvent.click(start)
  fireEvent.click(await screen.findByRole('button', { name: 'Log in' }))
  expect(await screen.findByText('Waiting for sign-in')).toBeInTheDocument()
})

it.each([
  ['prefilled', null],
  ['typed', '~/projects/scratch'],
])('a %s home path follows the computer picked: sent as ~/…, for that computer to read from its own home', async (_, typed) => {
  const runtimes = [{ name: 'claude-code', label: 'Claude Code', binary: 'claude', available: true, headless: false, has_hooks: true }]
  const laptop = { name: 'laptop', online: true, home_folder: '/Users/dev', default_folder: '/Users/dev/code', runtimes }
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code/web-app' }), undefined, [laptop as Partial<NodeInfo>], {
    home_folder: '/home/me',
  })
  const folder = await screen.findByRole('combobox')
  await waitFor(() => expect(folder).toHaveValue('~/code/web-app')) // the hub's home, shown as ~
  if (typed) fireEvent.change(folder, { target: { value: typed } })
  fireEvent.click(await screen.findByRole('button', { name: 'laptop' }))
  expect(folder).toHaveValue(typed ?? '~/code/web-app') // not the hub's absolute path
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ node: 'laptop', cwd: typed ?? '~/code/web-app' })
})

it('shows the model and effort last picked per machine and agent, and sends only what is shown', async () => {
  const sent: Record<string, unknown>[] = []
  const hubRuntimes = [
    {
      model_options: ['--model'],
      name: 'claude-code',
      label: 'Claude Code',
      binary: 'claude',
      available: true,
      has_hooks: true,
      headless: false,
      default_mode: 'agent',
      supports_model: true,
      models: [
        { id: 'opus', label: 'Opus' },
        { id: 'sonnet', label: 'Sonnet' },
      ],
      default_model: 'opus',
      effort_levels: [
        { id: 'low', label: 'Low' },
        { id: 'high', label: 'High' },
      ],
      default_effort: 'high',
    },
    {
      name: 'codex',
      label: 'Codex',
      binary: 'codex',
      available: true,
      has_hooks: true,
      headless: false,
      default_mode: 'agent',
      supports_model: true,
      models: [{ id: 'gpt-5.4', label: 'GPT-5.4' }],
      default_model: null,
      effort_levels: [{ id: 'xhigh', label: 'XHigh' }],
      default_effort: null,
    },
  ]
  const nodeRuntimes = [
    {
      ...hubRuntimes[0]!,
      default_model: 'sonnet',
      default_effort: 'low',
    },
  ]
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ token_name: 'phone', daemon_name: 'hub-box', default_folder: '~/projects' })),
    http.get(`${DAEMON_URL}/v1/runtimes`, () => HttpResponse.json(hubRuntimes)),
    http.get(`${DAEMON_URL}/v1/nodes`, () =>
      HttpResponse.json([{ name: 'gpu-node', online: true, default_folder: '/srv', runtimes: nodeRuntimes }]),
    ),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({ id: 'new1', name: 'new1' })
    }),
  )
  addDaemon()
  const root = createRootRoute({ component: () => <NewSessionDialog open trigger={<span />} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )

  const modelSelect = await screen.findByRole('combobox', { name: 'Model' })
  const effortSelect = screen.getByRole('combobox', { name: 'Effort' })
  expect(modelSelect).toHaveValue('opus')
  expect(effortSelect).toHaveValue('high')

  // Nothing picked yet for this agent: its own default, and the request says neither
  fireEvent.click(screen.getByRole('button', { name: 'Codex' }))
  expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('')
  expect(screen.getByRole('combobox', { name: 'Effort' })).toHaveValue('')

  // Switching to a remote node loads that node's remembered defaults for Claude Code
  fireEvent.click(screen.getByRole('button', { name: 'gpu-node' }))
  fireEvent.click(screen.getByRole('button', { name: 'Claude Code' }))
  expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('sonnet')
  expect(screen.getByRole('combobox', { name: 'Effort' })).toHaveValue('low')

  // Arguments that set the model leave none to pick, the remembered one neither shown nor sent
  const extra = screen.getByRole('textbox', { name: /Extra arguments/ })
  fireEvent.change(extra, { target: { value: '--model haiku' } })
  expect(screen.getByRole('combobox', { name: 'Model' })).toBeDisabled()
  expect(screen.getByRole('combobox', { name: 'Model' })).toHaveDisplayValue('Set by the extra arguments')
  expect(screen.getByText('Advanced · Low')).toBeInTheDocument()
  fireEvent.change(extra, { target: { value: '' } })
  expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('sonnet')

  // Changing effort to a concrete level sends both explicit model and effort
  fireEvent.change(screen.getByRole('combobox', { name: 'Effort' }), { target: { value: 'high' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ node: 'gpu-node', runtime: 'claude-code', model: 'sonnet', effort: 'high' })
})

it('sends no model when none was ever picked, nor the effort remembered once launch.args sets one', async () => {
  const sent: Record<string, unknown>[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, () => HttpResponse.json({ token_name: 'phone', daemon_name: 'hub-box', default_folder: '~/projects' })),
    http.get(
      `${DAEMON_URL}/v1/runtimes`,
      () =>
      HttpResponse.json([
        {
          name: 'claude-code', label: 'Claude Code', binary: 'claude', available: true, has_hooks: true, headless: false,
          default_mode: 'agent', supports_model: true, models: [{ id: 'opus', label: 'Opus' }], default_model: null,
          effort_levels: [{ id: 'high', label: 'High' }], default_effort: 'high', args_set: ['effort'],
        },
      ]), // prettier-ignore
    ),
    http.get(`${DAEMON_URL}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>)
      return HttpResponse.json({ id: 'new1', name: 'new1' })
    }),
  )
  addDaemon()
  const root = createRootRoute({ component: () => <NewSessionDialog open trigger={<span />} /> })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  expect(await screen.findByRole('combobox', { name: 'Model' })).toHaveValue('')
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).not.toHaveProperty('model')
  expect(sent[0]).not.toHaveProperty('effort')
})

beforeAll(() => {
  // Radix's switch measures itself.
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
})
const TWO_AGENTS = [
  { name: 'claude-code', binary: 'claude', available: true, headless: false },
  { name: 'codex', binary: 'codex', available: true, headless: true },
]
it('chooses the agent and the account it is given, or without a terminal', async () => {
  const work: AccountInfo = { id: 'work', runtime: 'codex', label: 'Work' }
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '', runtime: 'codex', account: 'Work' }), [work], [], {}, TWO_AGENTS)
  expect(await screen.findByRole('button', { name: 'Work' })).toHaveAttribute('aria-pressed', 'true')
  await pressStart()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ runtime: 'codex', account_id: 'work', headless: false })
  cleanup()
  const headless = show((daemonId) => ({ daemonId, node: null, cwd: '', runtime: 'codex', headless: true }), [], [], {}, TWO_AGENTS)
  expect(await screen.findByRole('switch', { name: 'Headless' })).toBeChecked()
  await pressStart()
  await waitFor(() => expect(headless).toHaveLength(1))
  expect(headless[0]).toMatchObject({ runtime: 'codex', headless: true })
})

it('falls back to its own choices where the computer has neither that agent nor that account', async () => {
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '', runtime: 'gone', account: 'Work', headless: true }), [])
  await screen.findByRole('button', { name: 'claude-code' })
  await pressStart()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ runtime: 'claude-code', headless: false })
  expect(sent[0]).not.toHaveProperty('account_id')
})

const RUNTIME = { name: 'claude-code', label: 'Claude Code', binary: 'claude', available: true, headless: false, has_hooks: true }
const BUILD_BOX = { name: 'build-box', online: true, home_folder: '/Users/dev', runtimes: [RUNTIME] } as Partial<NodeInfo>

/** A daemon with no folder but its home: every start is refused until it may create one. */
function folderless(created: () => Response | HttpResponse<Record<string, string>>) {
  const sent: Record<string, unknown>[] = []
  show(undefined, undefined, [BUILD_BOX], { home_folder: '/home/me' })
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions`, async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>
      sent.push(body)
      if (body.create_cwd) return created()
      return HttpResponse.json({ detail: 'the folder does not exist', code: 'directory_missing' }, { status: 409 })
    }),
  )
  return sent
}

const started = () => HttpResponse.json({ id: 'new1', name: 'new1' }, { status: 201 })
const createButton = () => screen.queryByRole('button', { name: 'Create and start' })

it('asks before a missing folder is created, with its whole path, and creates it only then', async () => {
  const sent = folderless(started)
  fireEvent.click(await screen.findByRole('button', { name: 'build-box' }))
  fireEvent.change(screen.getByRole('combobox', { name: 'Directory' }), { target: { value: '~/code/new' } })
  fireEvent.change(screen.getByRole('textbox', { name: /First message/ }), { target: { value: 'Plan the launch' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start' }))
  expect(await screen.findByText('/Users/dev/code/new')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull() // a question, not an error
  expect(sent).toHaveLength(1)
  expect(sent[0]).not.toHaveProperty('create_cwd')

  fireEvent.click(screen.getByRole('button', { name: 'Start' })) // Start asks again, it never creates
  await waitFor(() => expect(sent).toHaveLength(2))
  expect(sent[1]).not.toHaveProperty('create_cwd')
  fireEvent.click(await screen.findByRole('button', { name: 'Create and start' }))
  await waitFor(() => expect(sent).toHaveLength(3))
  expect(sent[2]).toMatchObject({ node: 'build-box', cwd: '~/code/new', prompt: 'Plan the launch', create_cwd: true })
})

it('takes the question away on Cancel, for another folder, and for another computer', async () => {
  const sent = folderless(started)
  const folder = await screen.findByRole('combobox', { name: 'Directory' })
  await screen.findByRole('button', { name: 'build-box' })
  const ask = async () => {
    fireEvent.change(folder, { target: { value: '/home/me/new' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await screen.findByRole('button', { name: 'Create and start' })
  }
  await ask()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await waitFor(() => expect(createButton()).toBeNull())
  await ask()
  fireEvent.change(folder, { target: { value: '/home/me/other' } })
  expect(createButton()).toBeNull()
  await ask()
  fireEvent.click(screen.getByRole('button', { name: 'build-box' }))
  expect(createButton()).toBeNull()
  expect(sent.some((body) => 'create_cwd' in body)).toBe(false)
})

it('says why when the folder could not be created', async () => {
  folderless(() => HttpResponse.json({ detail: 'could not create the folder /home/me/new: No space left' }, { status: 409 }))
  fireEvent.change(await screen.findByRole('combobox', { name: 'Directory' }), { target: { value: '~/new' } })
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Create and start' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('could not create the folder /home/me/new: No space left')
  expect(createButton()).toBeNull()
})

it('takes the question away when the dialog is closed: opened again, it asks nothing', async () => {
  showClosed()
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions`, () =>
      HttpResponse.json({ detail: 'the folder does not exist', code: 'directory_missing' }, { status: 409 }),
    ),
  )
  fireEvent.click(await screen.findByRole('button', { name: 'New' }))
  await pressStart()
  await screen.findByRole('button', { name: 'Create and start' })
  await close()
  fireEvent.click(screen.getByRole('button', { name: 'New' }))
  await screen.findByRole('button', { name: 'Start' })
  expect(createButton()).toBeNull()
})

it('starts nothing, by its button or by Enter, while the account asked for is not known yet', async () => {
  const work: AccountInfo = { id: 'work', runtime: 'claude-code', label: 'Work' }
  const sent = show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code', account: 'Work' }))
  let answer = () => {}
  const held = new Promise<void>((resolve) => (answer = resolve))
  server.use(
    http.get(`${DAEMON_URL}/v1/me`, async () => {
      await held
      return HttpResponse.json({ token_name: 'phone', daemon_name: 'box', accounts: [work] })
    }),
  )
  await screen.findByRole('button', { name: 'claude-code' })
  expect(screen.getByRole('button', { name: 'Start' })).toBeDisabled()
  fireEvent.keyDown(screen.getByRole('textbox', { name: /First message/ }), { key: 'Enter' })
  await new Promise((r) => setTimeout(r, 50))
  expect(sent).toHaveLength(0)
  answer()
  await pressStart()
  await waitFor(() => expect(sent).toHaveLength(1))
  expect(sent[0]).toMatchObject({ account_id: 'work' }) // never as Default
})

/** What the hub was asked about folders: `folders(typed, node)` answers. */
function listing(folders: (typed: string, node: string | null) => string[] | Promise<string[]> | null) {
  const asked: string[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/folders`, async ({ request }) => {
      expect(new URL(request.url).search).toBe('') // in the body only: an address is logged
      const { typed, node = null } = (await request.json()) as { typed: string; node?: string }
      asked.push(node ? `${node}:${typed}` : typed)
      const found = await folders(typed, node)
      return found ? HttpResponse.json({ folders: found }) : HttpResponse.json({ detail: 'Not Found' }, { status: 404 })
    }),
  )
  return asked
}

it('offers the folders there once typing pauses, and only then asks for them', async () => {
  show((daemonId) => ({ daemonId, node: null, cwd: '/home/me/code' }), undefined, [], { home_folder: '/home/me' })
  const asked = listing(() => ['/home/me/code/shop', '/home/me/code/shell'])
  const folder = await screen.findByRole('combobox', { name: 'Directory' })
  await waitFor(() => expect(folder).toHaveValue('~/code'))
  fireEvent.focus(folder)
  await new Promise((r) => setTimeout(r, 400))
  expect(asked).toEqual([]) // looked at, not typed in
  for (const value of ['~/code/', '~/code/s', '~/code/sh']) fireEvent.change(folder, { target: { value } })
  fireEvent.click(await screen.findByRole('option', { name: '~/code/shop' }))
  expect(asked).toEqual(['~/code/sh'])
  expect(folder).toHaveValue('~/code/shop')
  await new Promise((r) => setTimeout(r, 400))
  expect(asked).toHaveLength(1) // picked: nothing more to ask
  fireEvent.change(folder, { target: { value: 'shop' } }) // no path: only the sessions' folders can match
  await new Promise((r) => setTimeout(r, 400))
  expect(asked).toHaveLength(1)
})

it("never offers one computer's folders for another, also when its answer comes late", async () => {
  let late = (_: string[]) => {}
  show(undefined, undefined, [BUILD_BOX], { home_folder: '/home/me' })
  const asked = listing((_, node) => (node ? ['/Users/dev/code/site'] : new Promise((resolve) => (late = resolve))))
  const folder = await screen.findByRole('combobox', { name: 'Directory' })
  fireEvent.focus(folder)
  fireEvent.change(folder, { target: { value: '~/code/s' } })
  await waitFor(() => expect(asked).toEqual(['~/code/s']))
  fireEvent.click(await screen.findByRole('button', { name: 'build-box' }))
  late(['/home/me/code/shop'])
  expect(await screen.findByRole('option', { name: '~/code/site' })).toBeInTheDocument()
  expect(screen.queryByRole('option', { name: '~/code/shop' })).toBeNull()
  expect(asked).toEqual(['~/code/s', 'build-box:~/code/s'])
})

it('says nothing when the folders cannot be listed: an older hub, or an error', async () => {
  const sent = show()
  const asked = listing(() => null)
  const folder = await screen.findByRole('combobox', { name: 'Directory' })
  fireEvent.focus(folder)
  fireEvent.change(folder, { target: { value: '/srv/new' } })
  await waitFor(() => expect(asked).toEqual(['/srv/new']))
  await new Promise((r) => setTimeout(r, 100))
  expect(screen.queryByRole('alert')).toBeNull()
  fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
  await waitFor(() => expect(sent[0]).toMatchObject({ cwd: '/srv/new' }))
})

it('opens the new one in its group, by the project it was given last; the list stays where no group holds it', async () => {
  const groups = [
    { id: 'one', name: 'One', projects: ['acme/docs'], sessions: [], roles: [] },
    { id: 'two', name: 'Two', projects: ['acme/shop'], sessions: [], roles: [] },
  ]
  const made = { id: 'new1', name: 'new1', cwd: '/home/me/code' }
  const start = async (project?: string) => {
    show()
    cleanup()
    server.use(
      http.get(`${DAEMON_URL}/v1/chip-groups`, () => HttpResponse.json({ groups })),
      http.post(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json(wholeSession({ ...made, project: null }))),
      http.put(`${DAEMON_URL}/v1/sessions/new1/team`, () => HttpResponse.json(wholeSession({ ...made, project, project_source: 'set' }))),
    )
    const daemon = addDaemon()
    const preset = { daemonId: daemon.id, node: null, cwd: '/home/me/code', ...(project ? { project, setProject: true as const } : {}) }
    const root = createRootRoute({ component: () => <NewSessionDialog open preset={preset} trigger={<span />} /> })
    const router = createRouter({ routeTree: root, history: createMemoryHistory({ initialEntries: ['/?chip=one'] }) })
    const client = testClient()
    const Wrapper = wrapper(client)
    render(
      <Wrapper>
        <RouterProvider router={router} />
      </Wrapper>,
    )
    await screen.findByRole('button', { name: 'Start' })
    await answered(client)
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(router.state.location.pathname).toBe(`/d/${daemon.id}/s/new1`))
    const { chip } = router.state.location.search as { chip?: string }
    cleanup()
    return chip
  }
  expect(await start('acme/shop')).toBe('two')
  expect(await start('acme/docs')).toBe('one')
  expect(await start('acme/other')).toBe('one')
  expect(await start()).toBe('one')
})
