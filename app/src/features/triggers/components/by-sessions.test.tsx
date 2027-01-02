import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Trigger } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { fakeHub, session, type FakeHub } from '../test/hub'
import { at, byEvents, NOW, run } from '../test/timers'
import { TriggerApprovalCard } from './approval-card'
import { TriggerEditor } from './trigger-editor'
import { TriggerLine } from './trigger-line'
import { TriggerOpened } from './trigger-opened'

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} }) // prettier-ignore
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const SESSIONS = [session('builder'), session('writer'), session('keeper')]
const daemonOf = (hub: FakeHub) => useDaemonsStore.getState().daemons.find((d) => d.id === hub.id)!
const entryOf = (hub: FakeHub, trigger: Trigger) => ({ key: trigger.id, daemon: daemonOf(hub), trigger, timers: true })
function show(node: React.ReactNode) {
  const Wrapper = wrapper()
  return render(<Wrapper>{node}</Wrapper>)
}
const form = (hub: FakeHub, trigger?: Trigger, to?: string) =>
  show(<TriggerEditor hubs={[daemonOf(hub)]} trigger={trigger} to={to} onClose={vi.fn()} />)
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const pick = (name: string, value: string) => fireEvent.change(screen.getByRole('combobox', { name }), { target: { value } })
const sent = (hub: FakeHub) => hub.sent[0]![1] as Trigger
const HOLD = { name: 'Hold back when it runs a lot without you' }

it('a hub that has no such triggers does not offer them', async () => {
  form(fakeHub('box', { level: 2, sessions: SESSIONS }))
  await screen.findByRole('group', { name: 'Examples' })
  expect(screen.queryByRole('radio', { name: 'A session…' })).toBeNull()
})

it('a new one: whose doing, which, and whom it goes round with is said before it is made', async () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS, circle: ['review-it'] })
  form(hub)
  fireEvent.click(await screen.findByRole('radio', { name: 'A session…' }))
  press('Create')
  expect(screen.getAllByText('Choose a session.')).toHaveLength(2) // whose doing, and where it goes
  await screen.findAllByRole('option', { name: 'writer · shop' })
  pick('Watched session', 'writer')
  pick('Session', 'writer')
  expect(screen.getByText('It cannot wait for the session it goes to.')).toBeInTheDocument()
  pick('Session', 'builder')
  press('Failed')
  fireEvent.change(screen.getByRole('textbox', { name: 'What' }), { target: { value: 'Mend what the review found.' } })
  expect(await screen.findByText('Goes round with review-it: one round, then it stops.')).toBeInTheDocument()
  press('Create')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect(sent(hub).plan).toMatchObject({ when: null, events: { sessions: ['writer'], project: null, on: ['finished', 'failed'] } })
  expect(sent(hub).plan).not.toHaveProperty('hold_back')
})

it('an example picks no session: both are asked for, and the picked chip is brought into view', async () => {
  const seen = vi.fn()
  Element.prototype.scrollIntoView = seen
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  form(hub)
  await screen.findAllByRole('option', { name: 'writer · shop' })
  press('Wake the reviewer')
  expect(seen.mock.contexts).toEqual([screen.getByRole('button', { name: 'Wake the reviewer' })])
  const chosen = () =>
    ['Watched session', 'Session'].map((name) => screen.getByRole<HTMLSelectElement>('combobox', { name }).selectedOptions[0]!.text)
  expect(chosen()).toEqual(['Choose a session', 'Choose a session'])
  press('Create')
  expect(screen.getAllByText('Choose a session.')).toHaveLength(2)
  pick('Watched session', 'writer') // one is known: only the other is asked for
  expect(screen.getAllByText('Choose a session.')).toHaveLength(1)
  press('Check CI until green')
  expect(screen.getByRole('combobox', { name: 'Session' })).toHaveValue('')
  expect(screen.getByText('Choose a session.')).toBeInTheDocument()
  press('Wake the reviewer') // and the one chosen is not lost
  expect(chosen()).toEqual(['writer · shop', 'Choose a session'])
  expect(hub.sent).toEqual([])
})

it('from a session’s sheet: an example by what it does watches it, and asks whom to wake', async () => {
  form(fakeHub('box', { level: 3, sessions: SESSIONS }), undefined, 'builder')
  await screen.findAllByRole('option', { name: 'writer · shop' })
  expect(screen.getByRole('combobox', { name: 'Session' })).toHaveValue('builder')
  press('Wake the reviewer')
  expect(screen.getByRole('combobox', { name: 'Watched session' })).toHaveValue('builder')
  expect(screen.getByRole('combobox', { name: 'Session' })).toHaveValue('')
  press('Create')
  expect(screen.getAllByText('Choose a session.')).toHaveLength(1)
  press('Every Monday, fresh')
  expect(screen.getByRole('combobox', { name: 'Session' })).toHaveValue('builder')
})

const KEEPER_GONE = { count: 2, first: [{ session_id: 's-old', name: 'keeper', gone: true }, { session_id: 'writer', name: 'writer', gone: false }] } // prettier-ignore
const events = (...sessions: string[]) => ({ events: { sessions, project: null, on: ['finished' as const] } })

it('saved while one it names is gone: that one stays in its plan, until it is taken out', async () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  form(hub, byEvents('tell-me', { watched: KEEPER_GONE }, events('s-old', 'writer')))
  await screen.findAllByRole('option', { name: 'writer · shop' })
  expect(screen.getByRole('option', { name: 'keeper · gone' })).toBeInTheDocument()
  fireEvent.change(screen.getByRole('textbox', { name: 'What' }), { target: { value: 'Read it again.' } })
  press('Save')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect(sent(hub)).toMatchObject({ instruction: 'Read it again.', plan: { events: { sessions: ['s-old', 'writer'] } } })
  press('Remove watched session 1')
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
  press('Save')
  await waitFor(() => expect(hub.sent).toHaveLength(2))
  expect(hub.sent[1]![1]).toMatchObject({ plan: { events: { sessions: ['writer'] } } })
})

it('ended as all it names are gone: it starts again only with one that is there', async () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  const over = { ended: { at: at(13).toISOString(), why: 'archived' as const } }
  form(
    hub,
    byEvents(
      'tell-me',
      { instruction: 'Read it.', watched: { count: 1, first: KEEPER_GONE.first.slice(0, 1) } },
      { ...events('s-old'), ...over },
    ),
  )
  await screen.findAllByRole('option', { name: 'writer · shop' })
  press('Save and start')
  expect(screen.getByText('Choose a session that is there.')).toBeInTheDocument()
  expect(hub.sent).toEqual([])
  press('Another session') // beside it, or in its place
  pick('Watched session 2', 'writer')
  expect(screen.queryByText('Choose a session that is there.')).toBeNull()
  press('Save and start')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect(sent(hub)).toMatchObject({ enabled: true, plan: { events: { sessions: ['s-old', 'writer'] } } })
})

it('ended, and of a fourth one nobody says that it is gone: it may start again with it', async () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  const first = ['a', 'b', 'c'].map((name) => ({ session_id: name, name, gone: true }))
  const over = { ended: { at: at(13).toISOString(), why: 'archived' as const } }
  form(hub, byEvents('tell-me', { instruction: 'Read it.', watched: { count: 4, first } }, { ...events('a', 'b', 'c', 'd'), ...over }))
  await screen.findAllByRole('option', { name: 'writer · shop' })
  expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Watched session 4' }).selectedOptions[0]!.text).toBe('A session')
  press('Save and start')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect(sent(hub)).toMatchObject({ enabled: true, plan: { events: { sessions: ['a', 'b', 'c', 'd'] } } })
})

it('renamed, it still goes by the same: its events are sent as they were, and nothing else is switched', async () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS, triggers: [byEvents('tell-me')] })
  form(hub, hub.triggers[0])
  expect(await screen.findByRole('radio', { name: 'A session…' })).toBeChecked()
  press(/^More/)
  fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), { target: { value: 'tell-us' } })
  fireEvent.change(screen.getByRole('textbox', { name: 'What' }), { target: { value: 'Have a look.' } })
  press('Save')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect(sent(hub)).toMatchObject({
    name: 'tell-us',
    plan: { when: null, events: { sessions: ['writer'], project: null, on: ['finished'] } },
  })
  expect(sent(hub)).not.toHaveProperty('enabled')
  expect(sent(hub).plan).not.toHaveProperty('hold_back')
})

it('the switch: on at first, sent once it is off; never there for one an agent made, also once it is the owner’s', async () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  const mine = form(hub, byEvents('tell-me', { instruction: 'Look.' }))
  press(/^More/)
  expect(screen.getByRole('switch', HOLD)).toBeChecked()
  fireEvent.click(screen.getByRole('switch', HOLD))
  press('Save')
  await waitFor(() => expect(hub.sent).toHaveLength(1))
  expect(sent(hub).plan).toMatchObject({ hold_back: false })
  mine.unmount()
  form(hub, byEvents('theirs', { origin: { kind: 'owner', concierge: false, session_id: 'builder' } }))
  press(/^More/)
  expect(screen.queryByRole('switch', HOLD)).toBeNull()
})

it('slowed down: said in the list on a line of its own, and Full pace lifts it', async () => {
  const slowed = { gap: 600, runs: 50, next_from: at(14, 26).toISOString() } as const
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS, triggers: [byEvents('next-piece', { slowed, runs_24h: 96 })] })
  const entry = entryOf(hub, hub.triggers[0]!)
  const line = show(<ul><TriggerLine entry={entry} now={NOW.getTime()} sessionOf={() => undefined} onOpen={vi.fn()} /></ul>) // prettier-ignore
  expect(screen.getByText('slowed down: 50 runs without you · next from 14:26')).toBeInTheDocument()
  expect(screen.queryByText('96 runs in 24 hours')).toBeNull() // never both
  line.unmount()
  show(<TriggerOpened entry={entry} onClose={vi.fn()} />)
  expect(screen.getByText('Slowed down: 50 runs without you')).toBeInTheDocument()
  expect(screen.getByText('Next from 14:26 · at most one in 10 minutes')).toBeInTheDocument()
  expect(screen.queryByText('96 runs in 24 hours')).toBeNull()
  press('Full pace')
  await waitFor(() => expect(hub.sent).toEqual([['POST /v1/triggers/next-piece/full-pace', null]]))
})

it('paused after ten rounds: Go on; and one not held back says so', () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  const paused = byEvents(
    'tell-planner',
    { enabled: false, paused_by: 'rounds', needs_owner: 'rounds', runs_24h: 40 },
    { hold_back: false },
  )
  show(<TriggerOpened entry={entryOf(hub, paused)} onClose={vi.fn()} />)
  expect(screen.getByText('Paused: 10 rounds in an hour without you.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Go on' })).toBeInTheDocument()
  expect(screen.queryByText(/runs in 24 hours/)).toBeNull()
  expect(screen.getByText('Not held back when it runs a lot without you.')).toBeInTheDocument()
})

it('opened, one that closes a circle says whom it goes round with, and one that does not says nothing of it', () => {
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  const line = show(<TriggerOpened entry={entryOf(hub, byEvents('mend-it', { round_with: ['review-it'] }))} onClose={vi.fn()} />)
  expect(screen.getByText('Goes round with review-it: one round, then it stops.')).toBeInTheDocument()
  line.unmount()
  show(<TriggerOpened entry={entryOf(hub, byEvents('mend-it'))} onClose={vi.fn()} />)
  expect(screen.queryByText(/^Goes round with/)).toBeNull()
})

it('its history says whose doing each run was where it names several, and where it names one it does not repeat it', async () => {
  const told = (...names: string[]) => ({ count: names.length, what: 'finished' as const, first: names.map((name) => ({ session_id: name, name })) }) // prettier-ignore
  const runs = [
    run(2, at(13, 50), { by: 'event', told: told('builder') }),
    run(1, at(13, 40), { by: 'event', told: told('builder', 'writer') }),
  ]
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS, runs })
  const notes = async () => within(await screen.findByRole('list', { name: 'Runs' })).getAllByRole('listitem').map((li) => li.textContent) // prettier-ignore
  const several = show(<TriggerOpened entry={entryOf(hub, byEvents('note-it', {}, events('writer', 'builder')))} onClose={vi.fn()} />)
  expect(await notes()).toEqual([expect.stringContaining('builder finished'), expect.stringContaining('2 sessions finished')])
  several.unmount()
  show(<TriggerOpened entry={entryOf(hub, byEvents('mend-it', {}, events('builder')))} onClose={vi.fn()} />)
  expect((await notes())[0]).not.toContain('builder')
})

it('opened, one that is gone is marked among the first few, and past them once all are shown', async () => {
  const gone = { archived_at: at(9).toISOString() }
  const sessions = [session('a'), session('b', gone), session('c'), session('d'), session('e', gone)]
  const hub = fakeHub('box', { level: 3, sessions })
  const first = [['a', false], ['b', true], ['c', false]].map(([id, gone]) => ({ session_id: `${id}`, name: `${id}`, gone: !!gone })) // prettier-ignore
  show(
    <TriggerOpened
      entry={entryOf(hub, byEvents('mend-it', { watched: { count: 5, first } }, events('a', 'b', 'c', 'd', 'e')))}
      onClose={vi.fn()}
    />,
  )
  const more = screen.getByRole('button', { name: 'and 2 more' })
  const line = more.parentElement!
  expect(line).toHaveTextContent('a, b · gone, c and 2 more')
  fireEvent.click(more)
  await waitFor(() => expect(line).toHaveTextContent('a, b · gone, c, d, e · gone'))
})

it('the approval card: what it goes by, whom that means now, and all of them by a tap', async () => {
  const first = ['a', 'b', 'c'].map((name) => ({ session_id: name, name, gone: false }))
  const asks = byEvents(
    'next-piece',
    { content: 'c-next-piece', approval: { state: 'pending' }, needs_owner: 'approval', watched: { count: 10, first } },
    { events: { sessions: [], project: 'acme/shop', on: ['finished', 'failed'] } },
  )
  const hub = fakeHub('box', { level: 3, sessions: SESSIONS })
  show(<ul><TriggerApprovalCard daemonId={hub.id} trigger={asks} sessions={SESSIONS} /></ul>) // prettier-ignore
  const card = screen.getByRole('listitem')
  expect(card).toHaveTextContent('any session of shop finishes or fails, new ones too')
  expect(card).toHaveTextContent('a, b, c and 7 more')
  fireEvent.click(within(card).getByRole('button', { name: 'and 7 more' }))
  await waitFor(() => expect(card).toHaveTextContent('builder, writer, keeper'))
  fireEvent.click(within(card).getByRole('button', { name: 'Approve' }))
  fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /Approve/ }))
  // The hub takes a yes only from a page that showed them.
  await waitFor(() => expect(hub.sent).toEqual([['POST /v1/triggers/next-piece/approve', { content: 'c-next-piece', events_shown: true }]]))
})
