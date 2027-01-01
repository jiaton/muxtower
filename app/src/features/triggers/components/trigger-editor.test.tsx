import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { RuntimeInfo, Session, Trigger } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { fakeHub, session, type FakeHub } from '../test/hub'
import { at, NOW, outside, plan, timer } from '../test/timers'
import { here } from '../model/zone'
import { TriggerEditor } from './trigger-editor'

beforeEach(() => {
  // Radix's Switch measures itself; jsdom has no ResizeObserver.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} }) // prettier-ignore
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const ASK = 'Ask an agent in its session: "Check CI every 10 minutes until it is green."'
const SESSIONS = [
  session('builder', {
    team_role: 'builder',
    context: { tokens: 180_000, read_at: NOW.toISOString(), stale: false, over: false } as never,
  }),
  session('writer'),
]

function open(hubs: FakeHub[], more: { trigger?: Trigger; to?: string } = {}) {
  const onClose = vi.fn()
  const daemons = useDaemonsStore.getState().daemons.filter((d) => hubs.some((h) => h.id === d.id))
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <TriggerEditor hubs={daemons} onClose={onClose} {...more} />
    </Wrapper>,
  )
  return onClose
}

const pick = (name: string | RegExp, value: string) => fireEvent.change(screen.getByRole('combobox', { name }), { target: { value } })
const type = (name: string | RegExp, value: string) => fireEvent.change(screen.getByRole('textbox', { name }), { target: { value } })
const choose = (name: string) => fireEvent.click(screen.getByRole('radio', { name }))
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

it('a new timer: three questions, its name from the text, and it is made', async () => {
  const hub = fakeHub('box', { sessions: SESSIONS })
  const onClose = open([hub])
  expect(screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual(['When', 'Where', 'What', 'More'])
  press('Create')
  expect(screen.getAllByRole('alert').map((a) => a.textContent)).toEqual([
    'Pick a session.',
    'Say what the agent should do.',
    'Give it a name.',
  ])
  expect(hub.sent).toEqual([])
  choose('Repeats')
  await screen.findByRole('option', { name: 'builder · shop' })
  pick('Session', 'builder')
  expect(screen.getByText('144 runs a day. Each sends this whole conversation again: 180,000 tokens now.')).toBeInTheDocument()
  // a hub whose timers are for a session alone: nothing of the other places
  expect(screen.queryByText(/Fresh start|New session/)).toBeNull()
  type('What', 'Look at CI on the open pull request.')
  expect(screen.getByRole('textbox', { name: /^Name/ })).toHaveValue('look-at-ci')
  press('Create')
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  expect(hub.sent).toEqual([
    [
      'POST /v1/triggers',
      {
        name: 'look-at-ci',
        enabled: true,
        action: { kind: 'deliver', to: 'builder' },
        instruction: 'Look at CI on the open pull request.',
        filter: [],
        rate_per_hour: null,
        plan: { when: { kind: 'every', seconds: 600 }, events: null, ends: { when_done: false }, tell: 'always', browser_zone: here() },
      },
    ],
  ])
})

it('a text in Chinese: its name follows the schedule until one is typed', async () => {
  open([fakeHub('box', { sessions: SESSIONS, triggers: [timer('every-10-min')] })], { to: 'writer' })
  await screen.findByRole('option', { name: 'writer · shop' })
  const name = () => screen.getByRole('textbox', { name: /^Name/ })
  press(/^More/)
  type('What', '检查部署')
  choose('Repeats')
  await waitFor(() => expect(name()).toHaveValue('every-10-min-2'))
  type('Every', '20')
  expect(name()).toHaveValue('every-20-min')
  choose('From outside')
  expect(name()).toHaveValue('from-outside')
  type(/^Name/, 'deploys')
  choose('Repeats')
  expect(name()).toHaveValue('deploys')
})

it('says the cost from 24 runs a day on, without a number where none is known', async () => {
  open([fakeHub('box', { sessions: SESSIONS })], { to: 'writer' })
  await screen.findByRole('option', { name: 'writer · shop' })
  expect(screen.queryByText(/runs a day/)).toBeNull()
  choose('Repeats')
  pick('Unit', 'hours')
  type('Every', '1')
  expect(screen.getByText('24 runs a day. Each sends this whole conversation again.')).toBeInTheDocument()
  type('Every', '2')
  expect(screen.queryByText(/runs a day/)).toBeNull()
})

it('a hub away: what was typed stays, and it goes out when the hub is back', async () => {
  const hub = fakeHub('box', { sessions: SESSIONS })
  const onClose = open([hub], { to: 'builder' })
  type('What', 'Look at CI.')
  server.use(http.post('http://box.test/v1/triggers', () => HttpResponse.error(), { once: true }))
  press('Create')
  expect(await screen.findByText(/fetch/i)).toBeInTheDocument()
  expect(onClose).not.toHaveBeenCalled()
  expect(screen.getByRole('textbox', { name: 'What' })).toHaveValue('Look at CI.')
  press('Create')
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  expect(hub.sent).toHaveLength(1)
})

it('several hubs: it asks which, and a hub before timers makes only those from outside', async () => {
  const box = fakeHub('box', { sessions: SESSIONS })
  const old = fakeHub('old', { sessions: [session('buyer')], timers: false })
  open([box, old], { to: 'builder' })
  expect(screen.getByRole('radio', { name: 'Repeats' })).toBeInTheDocument()
  expect(await screen.findByText(ASK)).toBeInTheDocument()
  pick('Hub', old.id)
  await waitFor(() => expect(screen.queryByRole('radio', { name: 'Repeats' })).toBeNull())
  expect(screen.queryByText(ASK)).toBeNull() // no agent can set one up there
  await screen.findByRole('option', { name: 'buyer · shop' })
  expect(screen.getByRole('combobox', { name: 'Session' })).toHaveValue('') // the other hub's session is none of its own
  pick('Session', 'buyer')
  type('What', 'Read it.')
  press('Create')
  expect(await screen.findByLabelText('Trigger secret')).toHaveTextContent('made-up-secret-1')
  expect(box.sent).toEqual([])
  expect(old.sent[0]![1]).not.toHaveProperty('plan')
})

it('names the clock only where it is not the reader’s', async () => {
  const far = here() === 'Asia/Tokyo' ? 'America/New_York' : 'Asia/Tokyo'
  const hub = fakeHub('box', { sessions: SESSIONS })
  const daily = plan({ when: { kind: 'daily', time: '09:00', days: [] }, zone: far })
  open([hub], { trigger: timer('a', { instruction: 'x', plan: daily }) })
  expect(screen.getByText(/^(Tokyo|New York) time \(\d\d:\d\d here\)$/)).toBeInTheDocument()
  pick('Unit', 'hours')
  expect(screen.queryByText(/^(Tokyo|New York) time/)).toBeNull()
})

it('a zone this browser does not know: a moment by this device’s clock, one on days by the plan’s, each named', async () => {
  const mine = `${here().split('/').at(-1)!.replaceAll('_', ' ')} time`
  const hub = fakeHub('box', { sessions: SESSIONS })
  const once = plan({ when: { kind: 'once', at: at(16, 20).toISOString() }, zone: 'Not/A_Zone' })
  open([hub], { trigger: timer('a', { instruction: 'x', plan: once }) })
  expect(screen.getByLabelText('Time')).toHaveValue('16:20')
  expect(screen.getByText(mine)).toBeInTheDocument()
  choose('Repeats')
  pick('Unit', 'days')
  expect(screen.getByText('A Zone time')).toBeInTheDocument()
  choose('Once')
  fireEvent.change(screen.getByLabelText('Time'), { target: { value: '17:45' } })
  press('Save')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect((hub.sent[0]![1] as Trigger).plan).toMatchObject({ when: { kind: 'once', at: at(17, 45).toISOString() } })
})

it('no zone known to the hub, nor from this browser: it asks, and sends the one picked', async () => {
  const hub = fakeHub('box', { sessions: SESSIONS })
  server.use(
    http.get('http://box.test/v1/triggers/timers', () => HttpResponse.json({ available: true, zone: null })),
    http.post('http://box.test/v1/triggers', () => HttpResponse.json({ detail: 'no time zone known' }, { status: 400 }), { once: true }),
  )
  open([hub], { to: 'builder' })
  type('What', 'Look at CI.')
  press('Create')
  pick(await screen.findByRole('combobox', { name: 'Time zone' }).then(() => 'Time zone'), 'Europe/Berlin')
  press('Create')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect((hub.sent[0]![1] as Trigger).plan).toMatchObject({ browser_zone: 'Europe/Berlin' })
})

it('a timer’s edit stays a timer; an ended one is started with what it is given', async () => {
  const t = timer('check-ci', {
    instruction: 'Look at CI.',
    plan: plan({ next_at: null, ends: { when_done: true, runs: 50 }, ended: { at: at(9).toISOString(), why: 'runs' } }),
  })
  const hub = fakeHub('box', { sessions: SESSIONS, triggers: [t] })
  const onClose = open([hub], { trigger: t })
  expect(screen.getAllByRole('radio', { name: /Once|Repeats|From outside/ }).map((r) => r.textContent)).toEqual(['Once', 'Repeats'])
  await screen.findByRole('option', { name: 'builder · shop' }) // the hub has answered
  expect(screen.queryByText(ASK)).toBeNull() // only for a new one
  press(/^More/)
  expect(screen.getByRole('combobox', { name: 'Ends' })).toHaveTextContent('until done, 50 runs')
  choose('Only on failure or need')
  press('Save and start')
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  const { when, ends } = t.plan!
  expect(hub.sent[0]![1]).toMatchObject({ enabled: true, plan: { when, ends, tell: 'needs' } })
})

it('one from outside keeps all it had under More: conditions, repeats, limit, test and a new secret', async () => {
  const t = outside('deals', {
    instruction: 'Read it.',
    filter: [{ field: 'deal.price', op: 'contains', value: '9' }],
    dedupe: { days: 3, field: 'id' },
    rate_per_hour: 5,
  })
  const hub = fakeHub('box', { sessions: SESSIONS, triggers: [t] })
  server.use(http.post('http://box.test/v1/triggers/:id/secret', () => HttpResponse.json({ secret: 'made-up-secret-2' })))
  const onClose = open([hub], { trigger: t })
  expect(screen.queryByRole('radio', { name: 'Repeats' })).toBeNull()
  expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['A session', 'New session', 'Only a push'])
  press(/^More/)
  expect(screen.getByRole('group', { name: 'Filter 1' })).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Dedupe field' })).toHaveValue('id')
  press('Test')
  const test = await screen.findByRole('dialog', { name: 'Test deals' })
  expect(within(test).getByRole('textbox', { name: 'Sample payload' })).toBeInTheDocument()
  fireEvent.submit(within(test).getByRole('button', { name: 'Fire test' }).closest('form')!)
  fireEvent.click(within(test).getByRole('button', { name: 'Close' }))
  press('New secret')
  fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'New secret' }))
  expect(await screen.findByLabelText('Trigger secret')).toHaveTextContent('made-up-secret-2')
  press('Done')
  await screen.findByRole('button', { name: 'Save' })
  expect(hub.sent).toEqual([]) // the test's own form did not save this one
  press('Save')
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  expect(hub.sent).toEqual([
    [
      'PATCH /v1/triggers/deals',
      { name: 'deals', action: t.action, instruction: 'Read it.', filter: t.filter, dedupe: t.dedupe, clear_dedupe: false, rate_per_hour: 5, clear_rate: false },
    ],
  ]) // prettier-ignore
})

describe('a hub whose timers can do more than go into a session', () => {
  const MODES = [
    { id: 'plan', label: 'Plan first', dangerous: false },
    { id: 'auto', label: 'Auto', dangerous: false },
    { id: 'bypass', label: 'Bypass permissions', dangerous: true },
  ]
  const fresh = (can: boolean) => ({ capabilities: { fresh_start: can } as Session['capabilities'] })
  const more = {
    level: 2,
    sessions: [session('builder', fresh(true)), session('remote', fresh(false))],
    modes: [{ runtime: 'claude-code', mode: 'auto', label: 'Auto', configured: 'auto', held: null }],
    runtimes: [
      { name: 'claude-code', label: 'Claude Code', available: true, default_mode: 'auto', permission_modes: MODES },
    ] as unknown as RuntimeInfo[],
  }
  const sentBy = (hub: FakeHub) => hub.sent[0]![1] as Trigger

  it('a fresh start first: offered where the session can, and at a schedule’s cost; how much quiet is under More', async () => {
    const hub = fakeHub('box', more)
    open([hub], { to: 'remote' })
    await screen.findByRole('option', { name: 'builder · shop' })
    expect(screen.queryByRole('switch', { name: 'Fresh start first' })).toBeNull()
    pick('Session', 'builder')
    expect(screen.getByRole('switch', { name: 'Fresh start first' })).not.toBeChecked()
    choose('Repeats')
    press('Fresh start first')
    expect(screen.queryByText(/runs a day/)).toBeNull()
    expect(screen.getByRole('switch', { name: 'Fresh start first' })).toBeChecked()
    press(/^More/)
    expect(screen.getByRole('radio', { name: 'After an hour of quiet' })).toBeChecked()
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Start fresh' })).getByRole('radio', { name: 'Always' }))
    type('What', 'Look at CI.')
    press('Create')
    await waitFor(() => expect(hub.sent).toHaveLength(1))
    expect(sentBy(hub)).toMatchObject({ action: { kind: 'deliver', to: 'builder' }, plan: { fresh: 'always' } })
  })

  it('only New session is offered at the cost of a session that cannot start fresh', async () => {
    open([fakeHub('box', more)], { to: 'remote' })
    await screen.findByRole('option', { name: 'builder · shop' })
    choose('Repeats')
    expect(screen.queryByRole('button', { name: 'Fresh start first' })).toBeNull()
    press('New session')
    expect(screen.getByRole('textbox', { name: /^Folder/ })).toBeInTheDocument()
  })

  it('a new session: in the mode the hub tells; one above the default is said without opening More', async () => {
    const hub = fakeHub('box', more)
    open([hub])
    choose(await screen.findByRole('radio', { name: 'New session' }).then(() => 'New session'))
    type(/^Folder/, '~/code/shop')
    type('What', 'Read what was merged.')
    press(/^More/)
    const mode = () => screen.getByRole('combobox', { name: 'Permission mode' })
    await waitFor(() => expect(mode()).toHaveValue('auto'))
    expect(screen.queryByRole('textbox', { name: /^Message/ })).toBeNull()
    expect(screen.queryByText(/above your default/)).toBeNull()
    pick('Permission mode', 'bypass')
    press(/^More/)
    expect(screen.getByText('Permission mode: Bypass permissions, above your default')).toBeInTheDocument()
    press('Create')
    await waitFor(() => expect(hub.sent).toHaveLength(1))
    expect(sentBy(hub)).toMatchObject({
      action: { kind: 'start', cwd: '~/code/shop', runtime: 'claude-code', permission_mode: 'bypass' },
      instruction: 'Read what was merged.',
    })
    expect(sentBy(hub).action).not.toHaveProperty('message')
  })

  it('only a push: it asks what the push says, and nothing about an agent', async () => {
    const hub = fakeHub('box', more)
    open([hub])
    choose(await screen.findByRole('radio', { name: 'Only a push' }).then(() => 'Only a push'))
    press('Create')
    expect(screen.getAllByRole('alert').map((a) => a.textContent)).toContain('Say what the push says.')
    type('What the push says', 'a'.repeat(301))
    expect(screen.getByText('301 of 300 characters')).toBeInTheDocument()
    expect(screen.getByText('A push shows at most 300 characters.')).toBeInTheDocument()
    press('Create')
    expect(hub.sent).toEqual([])
    type('What the push says', 'Time to stand up.')
    expect(screen.queryByRole('radiogroup', { name: 'Tell me' })).toBeNull()
    press('Create')
    await waitFor(() => expect(hub.sent).toHaveLength(1))
    expect(sentBy(hub)).toMatchObject({ action: { kind: 'notify' }, instruction: 'Time to stand up.' })
  })

  it('a changed one keeps its fresh start while its session is not there', async () => {
    const t = timer('notes', { instruction: 'Write.', action: { kind: 'deliver', to: 'gone' }, plan: plan({ fresh: 'quiet' }) })
    const hub = fakeHub('box', { ...more, triggers: [t] })
    open([hub], { trigger: t })
    await screen.findByRole('option', { name: 'builder · shop' })
    press('Save')
    await waitFor(() => expect(hub.sent).toHaveLength(1))
    expect(sentBy(hub)).toMatchObject({ plan: { fresh: 'quiet' } })
  })
})

it('the examples in a row under what an agent can be asked; one tapped fills in the form, and the next takes its place', async () => {
  const hub = fakeHub('box', { sessions: SESSIONS, level: 2 })
  open([hub], { to: 'builder' })
  const row = await screen.findByRole('group', { name: 'Examples' })
  expect(screen.getByText(ASK).compareDocumentPosition(row) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  const chips = within(row).getAllByRole('button')
  expect(chips.map((b) => b.textContent)).toEqual([
    'Every morning at 9 in a new session',
    'Every Monday, fresh start first',
    'Check the CI until it is green',
  ])
  choose('Once') // what was chosen before gives way
  fireEvent.click(chips[2]!)
  expect(chips[2]).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByRole('radio', { name: 'Repeats' })).toBeChecked()
  expect(screen.getByRole('textbox', { name: 'What' })).toHaveValue('Look at CI. Done when it is green.')
  expect(screen.getByRole('combobox', { name: 'Session' })).toHaveValue('builder')
  fireEvent.click(chips[0]!)
  expect(screen.getByRole('radio', { name: 'New session' })).toBeChecked()
  expect(screen.getByLabelText('Time')).toHaveValue('09:00')
  expect(screen.getByRole('textbox', { name: 'What' })).toHaveValue('') // the other's text went with it
  expect(hub.sent).toEqual([]) // nothing is made by a tap
})

it('no examples in the form of one that is there', async () => {
  const hub = fakeHub('box', { sessions: SESSIONS, level: 2 })
  open([hub], { trigger: timer('check-ci') })
  await screen.findByRole('option', { name: 'builder · shop' })
  expect(screen.queryByRole('group', { name: 'Examples' })).toBeNull()
  expect(screen.queryByText(ASK)).toBeNull()
})
