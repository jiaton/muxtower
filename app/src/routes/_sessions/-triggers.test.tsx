import { RouterProvider, createMemoryHistory, createRootRoute, createRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { WithTriggers } from '@/features/triggers/test/follow'
import { fakeHub, session } from '@/features/triggers/test/hub'
import { NOW, at, outside, plan, run, timer } from '@/features/triggers/test/timers'
import { here } from '@/features/triggers/model/zone'
import { useDaemonsStore } from '@/lib/daemons/store'
import { preloadRoute, testClient, wrapper } from '@/test/render'
import { Route } from './triggers'

const state = vi.hoisted(() => ({ split: true }))
vi.mock('@/lib/use-media-query', async (actual) => {
  const real = await actual<typeof import('@/lib/use-media-query')>()
  return { ...real, useMediaQuery: (query: string) => (query === real.SPLIT_QUERY ? state.split : false) }
})

beforeAll(() => preloadRoute(Route), 60_000)
beforeEach(() => {
  // Radix's Switch measures itself; jsdom has no ResizeObserver.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} }) // prettier-ignore
  state.split = true
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function openPage() {
  const root = createRootRoute()
  const layout = createRoute({ getParentRoute: () => root, id: '_sessions' })
  const page = createRoute({ getParentRoute: () => layout, path: 'triggers', component: Route.options.component })
  const home = createRoute({ getParentRoute: () => layout, path: '/', component: () => <p>the list</p> })
  const settings = createRoute({ getParentRoute: () => root, path: '/settings/$category/$page', component: () => <p>its settings</p> })
  const router = createRouter({
    routeTree: root.addChildren([layout.addChildren([page, home]), settings]),
    history: createMemoryHistory({ initialEntries: ['/triggers'] }),
  })
  const client = testClient()
  const Wrapper = wrapper(client)
  render(
    <Wrapper>
      <WithTriggers>
        <RouterProvider router={router as never} />
      </WithTriggers>
    </Wrapper>,
  )
  return client
}

/** Opens a menu by its key. */
const openMenu = (trigger: HTMLElement) => {
  trigger.focus()
  fireEvent.keyDown(trigger, { key: 'Enter' })
}

const ENDED = timer('old-build-check', {
  plan: plan({ when: { kind: 'every', seconds: 1800 }, runs: 50, next_at: null, ends: { when_done: false, runs: 50 }, ended: { at: at(16, 30, 28).toISOString(), why: 'runs' } }),
  last_run: run(50, at(16, 30, 28), { result: 'finished' }),
}) // prettier-ignore
const CI = timer('check-ci', { plan: plan({ ends: { when_done: true } }), last_run: run(6, at(14, 14)) })
const BACKUP = timer('nightly-backup-check', {
  enabled: false, paused_by: 'failures', needs_owner: 'failures', last_run: run(9, at(2), { result: 'failed' }),
  plan: plan({ when: { kind: 'daily', time: '02:00', days: [] }, next_at: null }),
}) // prettier-ignore
const REVIEWS = outside('watch-reviews', {
  approval: { state: 'pending' }, needs_owner: 'approval', origin: { kind: 'agent', session_id: 'builder', concierge: false }, instruction: 'Read the review.',
}) // prettier-ignore

const row = async (name: string) => (await screen.findByText(name)).closest('li')!

it('lists every trigger, what needs the owner first, the ended folded', async () => {
  fakeHub('box', { triggers: [ENDED, CI, outside('price-alert', { action: { kind: 'deliver', to: 'buyer@deals' } }), BACKUP, REVIEWS] })
  openPage()
  const list = await screen.findByRole('list', { name: 'Triggers' }, { timeout: 10_000 })
  expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'watch-reviewswaits for your approvalfrom outside·builder·by the agent',
    'nightly-backup-checkpausedevery day 02:00·builderfailed 02:00',
    'check-ciin 4 minevery 10 min·buildernothing new 14:14',
    'price-alertfrom outside·buyer@deals',
  ]) // prettier-ignore
  expect(screen.queryByText('old-build-check')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Ended · 1' }))
  expect((await row('old-build-check')).textContent).toBe('old-build-checkended, 50 runsevery 30 min·builderfinished Mon 16:30')
})

it('names the Concierge once: in its own timer’s line by where that goes, and who made it once opened', async () => {
  const by = (session_id: string, concierge = false) => ({ kind: 'agent' as const, session_id, concierge })
  fakeHub('box', {
    sessions: [session('helper', { name: 'Concierge', role: 'concierge' }), session('builder')],
    triggers: [
      timer('own', { session_id: 'helper', action: { kind: 'deliver', to: 'helper' }, origin: by('helper') }),
      timer('for-it', { session_id: 'helper', action: { kind: 'deliver', to: 'helper' }, origin: by('builder') }),
      timer('for-another', { session_id: 'builder', origin: by('helper', true) }),
    ],
  })
  openPage()
  await waitFor(async () => expect(await row('for-another')).toHaveTextContent('builder·by the Concierge'))
  expect(await row('for-it')).toHaveTextContent('Concierge·by the agent')
  expect(await row('own')).toHaveTextContent('Concierge')
  expect(await row('own')).not.toHaveTextContent('by the')
  fireEvent.click(screen.getByText('own'))
  expect(await screen.findByText('by the Concierge', { selector: '[role="dialog"] *' })).toBeInTheDocument()
})

it('on a phone it is a sheet, New on its title’s line', async () => {
  state.split = false
  fakeHub('box', { triggers: [CI] })
  openPage()
  const sheet = await screen.findByRole('dialog', { name: 'Triggers' }, { timeout: 10_000 })
  expect(within(sheet).getByRole('button', { name: 'New' })).toBeInTheDocument()
  expect(await within(sheet).findByText('check-ci')).toBeInTheDocument()
})

it('a zone this browser does not know: the page stands, its ended one too', async () => {
  const over = { ...ENDED, plan: { ...ENDED.plan!, zone: 'Not/AZone', ends: { when_done: false, on: '2026-12-28' } } }
  fakeHub('box', { triggers: [CI, over] })
  openPage()
  expect(await screen.findByText('check-ci')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Ended · 1' }))
  expect(await row('old-build-check')).toBeInTheDocument()
})

it('no hub answers: the page stays and says so, and fills once one does', async () => {
  const hub = fakeHub('box', { triggers: [CI], down: true })
  const client = openPage()
  expect(await screen.findByText(/^box: /)).toBeInTheDocument()
  expect(screen.queryByText('No triggers yet')).toBeNull()
  expect(screen.queryByText(/^Ask an agent/)).toBeNull()
  expect(screen.queryByText('its settings')).toBeNull()
  hub.back()
  await client.refetchQueries()
  expect(await screen.findByText('check-ci')).toBeInTheDocument()
  expect(screen.queryByText(/^box: /)).toBeNull()
})

it('one answers without timers, another is down: to the settings', async () => {
  fakeHub('old', { timers: false })
  fakeHub('box', { down: true })
  openPage()
  expect(await screen.findByText('its settings')).toBeInTheDocument()
})

it('with none, it says so and offers New, and examples that open it filled in', async () => {
  fakeHub('box')
  openPage()
  expect(await screen.findByText('No triggers yet')).toBeInTheDocument()
  expect(screen.getByText(/^Ask an agent in its session: /)).toBeInTheDocument()
  await waitFor(() => expect(screen.getByRole('button', { name: 'New' })).toBeEnabled())
  const list = screen.getByRole('list', { name: 'Examples' }) // what this hub's timers can do
  expect(
    within(list)
      .getAllByRole('button')
      .map((b) => b.textContent),
  ).toEqual(['Check the CI until it is greenevery 10 min, until done'])
  expect(screen.getAllByRole('button')).toHaveLength(2)
  fireEvent.click(within(list).getByRole('button'))
  const form = await screen.findByRole('dialog', { name: 'New trigger' })
  expect(within(form).getByText(/^Ask an agent in its session: /)).toBeInTheDocument()
  expect(within(form).getByRole('textbox', { name: 'What' })).toHaveValue('Look at CI. Done when it is green.')
})

it('a row’s menu, by keyboard: Run now, Pause, Delete; what the hub refuses is said in the row', async () => {
  const hub = fakeHub('box', { triggers: [CI] })
  openPage()
  const more = within(await row('check-ci')).getByRole('button', { name: 'More for check-ci' })
  openMenu(more)
  expect((await screen.findAllByRole('menuitem')).map((i) => i.textContent?.replace(/[a-z]$/, ''))).toEqual([
    expect.stringContaining('Run no'),
    expect.stringContaining('Paus'),
    expect.stringContaining('Edi'),
    expect.stringContaining('Delet'),
  ])
  fireEvent.click(screen.getByRole('menuitem', { name: /Run now/ }))
  expect(await within(await row('check-ci')).findByText('a run is already waiting')).toBeInTheDocument()
  openMenu(more)
  fireEvent.click(await screen.findByRole('menuitem', { name: /Pause/ }))
  await waitFor(() => expect(hub.sent).toHaveLength(2))
  expect(hub.sent).toEqual([
    ['POST /v1/triggers/check-ci/run', null],
    ['PATCH /v1/triggers/check-ci', { enabled: false, clear_dedupe: false, clear_rate: false }],
  ])
  openMenu(more)
  fireEvent.click(await screen.findByRole('menuitem', { name: /Delete/ }))
  fireEvent.click(within(await screen.findByRole('alertdialog', { name: 'Delete check-ci?' })).getByRole('button', { name: /^Delete/ }))
  expect(await screen.findByText('No triggers yet')).toBeInTheDocument()
})

it('offers no Run now to a paused one, and only what is left to a rejected one', async () => {
  fakeHub('box', { triggers: [BACKUP, timer('no-thanks', { approval: { state: 'rejected' } })] })
  openPage()
  openMenu(within(await row('nightly-backup-check')).getByRole('button', { name: /^More/ }))
  expect(await screen.findByRole('menuitem', { name: /Resume/ })).toBeInTheDocument()
  expect(screen.queryByRole('menuitem', { name: /Run now/ })).toBeNull()
  fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' })
  const rejected = await row('no-thanks')
  expect(rejected).toHaveTextContent('rejected')
  openMenu(within(rejected).getByRole('button', { name: /^More/ }))
  expect((await screen.findAllByRole('menuitem')).map((i) => i.textContent)).toEqual([
    expect.stringContaining('Edit'),
    expect.stringContaining('Delete'),
  ])
})

it('offers no Run now to one that waits for approval: the hub would refuse it', async () => {
  const asks = timer('evening-review', { approval: { state: 'pending' }, needs_owner: 'approval', plan: plan({ next_at: null }) })
  fakeHub('box', { triggers: [asks] })
  openPage()
  openMenu(within(await row('evening-review')).getByRole('button', { name: /^More/ }))
  expect(await screen.findByRole('menuitem', { name: /Delete/ })).toBeInTheDocument()
  expect(screen.queryByRole('menuitem', { name: /Run now/ })).toBeNull()
})

it('a reminder no device took yet: short in its row, whole once opened and in its runs; Run now makes the next try', async () => {
  const first = at(14, 8)
  const tries = run(1, first, { trigger_id: 'call', name: 'call', state: 'waiting', result: null, ended_at: null, session_id: null })
  const when = { kind: 'once', at: first.toISOString() } as const
  const call = timer('call', { action: { kind: 'notify' }, session_id: null, plan: plan({ when, next_at: null }), run: tries })
  fakeHub('box', { triggers: [call], runs: [tries] })
  openPage()
  const line = await row('call')
  expect(line).toHaveTextContent('no device yet')
  fireEvent.click(within(line).getByRole('button', { name: /^call/ }))
  const opened = await screen.findByRole('dialog', { name: 'call' })
  expect(within(opened).getByText('No device took it yet, tries again until 15:08')).toBeInTheDocument()
  expect(await within(opened).findByText(/no device took it yet, tries again until 15:08/)).toBeInTheDocument()
  expect(within(opened).getByRole('button', { name: 'Run now' })).toBeEnabled()
})

it('a schedule the hub cannot read: said so, with no time, and neither Run now nor Resume', async () => {
  fakeHub('box', { triggers: [timer('from-later', { enabled: false, plan: plan({ when: null, next_at: null }) })] })
  openPage()
  const line = await row('from-later')
  expect(line.textContent).toBe("from-laterThis muxtower can't read its schedule·builder")
  openMenu(within(line).getByRole('button', { name: /^More/ }))
  expect((await screen.findAllByRole('menuitem')).map((i) => i.textContent)).toEqual([
    expect.stringContaining('Set a time'),
    expect.stringContaining('Delete'),
  ])
})

it('opened: the next time, what it is, and its history with the quiet runs in one line', async () => {
  const quiet = [14, 4].map((m) => run(20 + m, at(14, m)))
  fakeHub('box', { triggers: [CI], runs: [...quiet, run(3, at(13, 54), { result: 'finished' })] })
  openPage()
  fireEvent.click(within(await row('check-ci')).getByRole('button', { name: /^check-ci/ }))
  const dialog = await screen.findByRole('dialog', { name: 'check-ci' })
  expect(within(dialog).getByText('Next: in 4 min')).toBeInTheDocument()
  expect(dialog).toHaveTextContent('every 10 min, until done·builder·144 runs a day')
  const lines = await within(dialog).findByRole('list', { name: 'Runs' })
  expect(within(lines).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['nothing new ×214:04–14:14', 'finished13:54']) // prettier-ignore
  expect(within(dialog).getByRole('button', { name: 'Run now' })).toBeEnabled()
})

it('paused by its failures says so, with Resume; paused by the owner, only that', async () => {
  fakeHub('box', { triggers: [BACKUP, timer('mine', { enabled: false, paused_by: 'owner', plan: plan({ next_at: null }) })] })
  openPage()
  fireEvent.click(within(await row('nightly-backup-check')).getByRole('button', { name: /^nightly/ }))
  const dialog = await screen.findByRole('dialog', { name: 'nightly-backup-check' })
  expect(within(dialog).getByText('Paused after 3 failures')).toBeInTheDocument()
  expect(within(dialog).getByRole('button', { name: 'Resume' })).toBeEnabled()
  fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
  fireEvent.click(within(await row('mine')).getByRole('button', { name: /^mine/ }))
  expect(within(await screen.findByRole('dialog', { name: 'mine' })).getByText('Paused')).toBeInTheDocument()
})

it('one that waits for approval opens its card', async () => {
  fakeHub('box', { triggers: [REVIEWS] })
  openPage()
  fireEvent.click(within(await row('watch-reviews')).getByRole('button', { name: /^watch-reviews/ }))
  const dialog = await screen.findByRole('dialog', { name: 'watch-reviews' })
  expect(within(dialog).getByText('Approve trigger watch-reviews?')).toBeInTheDocument()
  expect(within(dialog).getByRole('button', { name: 'Approve' })).toBeInTheDocument()
})

it('Start again sends an ended one its own plan', async () => {
  const hub = fakeHub('box', { triggers: [ENDED] })
  openPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Ended · 1' }))
  fireEvent.click(screen.getByRole('button', { name: 'Start old-build-check again' }))
  const { when, ends, tell } = ENDED.plan!
  await waitFor(() =>
    expect(hub.sent).toEqual([
      [
        'PATCH /v1/triggers/old-build-check',
        { enabled: true, plan: { when, events: null, ends, tell, browser_zone: here() }, clear_dedupe: false, clear_rate: false },
      ],
    ]),
  )
})

it('a computer paired before its hub: one line, and what is done goes to the hub', async () => {
  const node = fakeHub('laptop', { triggers: [CI], node: true })
  const hub = fakeHub('box', { triggers: [CI] })
  openPage()
  const list = await screen.findByRole('list', { name: 'Triggers' }, { timeout: 10_000 })
  expect(within(list).getAllByRole('listitem')).toHaveLength(1)
  expect(list).not.toHaveTextContent('box') // one hub: no line names it
  openMenu(within(list).getByRole('button', { name: /^More/ }))
  fireEvent.click(await screen.findByRole('menuitem', { name: /Pause/ }))
  await waitFor(() => expect(hub.sent.map(([what]) => what)).toEqual(['PATCH /v1/triggers/check-ci']))
  fireEvent.click(screen.getByRole('button', { name: 'New' }))
  fireEvent.change(await screen.findByRole('textbox', { name: 'What' }), { target: { value: 'Look at the deploy' } })
  await screen.findByRole('option', { name: 'builder · shop' })
  fireEvent.change(screen.getByRole('combobox', { name: 'Session' }), { target: { value: 'builder' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create' }))
  await waitFor(() => expect(hub.sent.at(-1)![0]).toBe('POST /v1/triggers'))
  expect(node.sent).toEqual([])
  expect(node.reads()).toBe(0)
})

it('a hub from before timers and one that cannot be reached: the page leads to the settings', async () => {
  fakeHub('old', { triggers: [outside('deals')], timers: false })
  fakeHub('gone', { down: true })
  openPage()
  expect(await screen.findByText('its settings')).toBeInTheDocument()
})

it('a hub that cannot be reached beside one with timers: its error, and the other’s triggers', async () => {
  fakeHub('gone', { down: true })
  fakeHub('box', { triggers: [CI] })
  openPage()
  expect(await row('check-ci')).toBeInTheDocument()
  expect(await screen.findByText(/^gone: /)).toBeInTheDocument()
  expect(screen.queryByText(/Loading/)).toBeNull()
})

it('no hub has timers: the page leads to its settings', async () => {
  fakeHub('old', { triggers: [outside('deals')], timers: false })
  openPage()
  expect(await screen.findByText('its settings')).toBeInTheDocument()
})

it('a hub before timers beside a new one: its triggers are listed with what it knows, each line names its hub, and open as they did', async () => {
  fakeHub('new', { triggers: [CI] })
  const old = outside('deals', { action: { kind: 'notify' }, approval: { state: 'pending' } })
  delete old.session_id
  delete old.plan
  fakeHub('old', { triggers: [old], timers: false })
  openPage()
  expect((await row('deals')).textContent).toBe('dealswaits for your approvalfrom outside·only a push·old')
  expect(await row('check-ci')).toHaveTextContent('new')
  fireEvent.click(within(await row('deals')).getByRole('button', { name: /^deals/ }))
  const dialog = await screen.findByRole('dialog', { name: 'deals' })
  expect(within(dialog).getByLabelText('Show')).toHaveTextContent('SettingsTestLog')
})
