import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Session, Trigger } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { useFollowSessions } from '../api/use-follow-sessions'
import { useSession } from '@/features/sessions/api/use-sessions'
import { fakeHub, session } from '../test/hub'
import { at, byEvents, NOW, outside, plan, run, timer } from '../test/timers'
import { SessionTriggersDialog, useSessionClock } from './session-triggers'

beforeEach(() => {
  // Radix's Switch and Popover measure themselves; jsdom has no ResizeObserver.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} }) // prettier-ignore
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const ASK = 'Ask an agent in its session: "Check CI every 10 minutes until it is green."'
const CI = timer('check-ci', { plan: plan({ ends: { when_done: true } }) })
const DEPLOY = timer('look-at-deploy', {
  origin: { kind: 'agent', concierge: false },
  plan: plan({ when: { kind: 'once', at: at(16, 20).toISOString() }, next_at: at(16, 20).toISOString() }),
})
const REVIEWS = outside('watch-reviews', { approval: { state: 'pending' }, needs_owner: 'approval' })
const BACKUP = timer('backup', { enabled: false, paused_by: 'failures', needs_owner: 'failures', plan: plan({ next_at: null }) })
/** Its run waits until the owner has not written there for an hour. */
const NOTES = timer('notes', {
  plan: plan({ fresh: 'quiet' }),
  run: run(1, at(14), { state: 'waiting', result: null, reason: 'not_quiet', handed_at: null, ended_at: null }),
})
const OVER = timer('old', { plan: plan({ next_at: null, ended: { at: at(9).toISOString(), why: 'done' } }) })

function Badge({ daemonId }: { daemonId: string }) {
  useFollowSessions()
  return useSessionClock(daemonId, 'builder') ?? <p>no clock</p>
}
function Menu({ daemonId }: { daemonId: string }) {
  useFollowSessions()
  return <SessionTriggersDialog daemonId={daemonId} sessionId="builder" onClose={() => {}} />
}

function show(way: 'badge' | 'menu', triggers: Trigger[]) {
  const hub = fakeHub('box', { triggers, sessions: [session('builder', { source: 'launched' })] })
  const Wrapper = wrapper()
  render(<Wrapper>{way === 'badge' ? <Badge daemonId={hub.id} /> : <Menu daemonId={hub.id} />}</Wrapper>)
  return hub
}

/** Opened from the badge, or from the menu: the same sheet. */
async function sheet(way: 'badge' | 'menu') {
  if (way === 'badge') fireEvent.click(await screen.findByRole('button', { name: /^(Next run|Paused|Runs|Waits)/ }))
  return screen.findByRole('dialog', { name: 'Triggers' })
}

describe.each(['badge', 'menu'] as const)('a session’s triggers, from its %s', (way) => {
  it('every one aimed at it, with what can be done, the ended folded', async () => {
    show(way, [CI, DEPLOY, REVIEWS, BACKUP, OVER, timer('another', { session_id: 'writer' })])
    const box = await sheet(way)
    await within(box).findByText('check-ci')
    const list = within(box).getByRole('list', { name: 'Triggers' })
    expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'watch-reviewswaits for your approvalfrom outsideReview Delete',
      'backupPaused after 3 failuresevery 10 min Resume Delete',
      'check-ciin 4 minevery 10 min, until done Run now Pause Delete',
      'look-at-deployin 2 honce, 16:20·by the agent Run now Pause Delete',
    ]) // prettier-ignore
    expect(within(box).getByRole('button', { name: 'Ended · 1' })).toBeInTheDocument()
  })

  it('Run now that would clear what the owner just wrote asks first, again when they wrote since, and sends the hub’s own time', async () => {
    const hub = show(way, [NOTES])
    // as the hub writes it: finer than a Date holds, so one made from it would be another text
    const first = at(14, 10).toISOString().replace('.000Z', '.123456+00:00')
    const second = at(14, 18).toISOString().replace('.000Z', '.654321+00:00')
    const answers = [first, second, null]
    const sent: unknown[] = []
    server.use(
      http.post('http://box.test/v1/triggers/notes/run', async ({ request }) => {
        const text = await request.text()
        sent.push(text ? JSON.parse(text) : null)
        const wrote = answers.shift()
        return wrote
          ? HttpResponse.json(
              { detail: 'you wrote there', code: 'owner_wrote', session_id: 'builder', owner_wrote_at: wrote, only_activity: false },
              { status: 409 },
            )
          : HttpResponse.json(run(1, at(14, 20), { state: 'queued' }), { status: 201 })
      }),
    )
    const box = await sheet(way)
    fireEvent.click(await within(box).findByRole('button', { name: 'Run now' }))
    const ask = await screen.findByRole('alertdialog', { name: 'Run notes now?' })
    expect(ask).toHaveTextContent('You wrote to builder 9 minutes ago. Start it fresh now?')
    expect(sent).toEqual([null])
    fireEvent.click(within(ask).getByRole('button', { name: /Start fresh/ }))
    expect(await within(ask).findByText('You wrote to builder 1 minute ago. Start it fresh now?')).toBeInTheDocument()
    expect(within(ask).queryByText('you wrote there')).toBeNull() // asked, not an error
    fireEvent.click(within(ask).getByRole('button', { name: /Start fresh/ }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(sent).toEqual([null, { owner_wrote_at: first }, { owner_wrote_at: second }])
    expect(hub.sent).toEqual([])
  })

  it('the name goes first in the sheet: why one rests is short there, and whole where it is opened', async () => {
    const gone = timer('careful-work', { enabled: false, paused_by: 'mode', needs_owner: 'mode', plan: plan({ next_at: null }) })
    show(way, [gone])
    const box = await sheet(way)
    expect(await within(box).findByText('Paused: mode is gone')).toBeInTheDocument()
    fireEvent.click(within(box).getByText('careful-work'))
    expect(await screen.findByText(/^Paused: its permission mode is gone/)).toBeInTheDocument()
  })

  it('a run that waits for something else, or is under way, leaves no Run now', async () => {
    const busy = timer('busy', { run: run(1, at(14), { state: 'waiting', result: null, reason: 'busy', number: null, handed_at: null }) })
    const going = timer('going', { run: run(1, at(14), { state: 'going', result: null }) })
    show(way, [busy, going])
    const box = await sheet(way)
    await within(box).findByText('going')
    expect(within(box).queryByRole('button', { name: 'Run now' })).toBeNull()
  })

  it('another refusal, with no code, is no question: the hub’s words stand in the sheet', async () => {
    show(way, [NOTES]) // its Run now is refused (`fakeHub`)
    const box = await sheet(way)
    fireEvent.click(await within(box).findByRole('button', { name: 'Run now' }))
    expect(await within(box).findByText('a run is already waiting')).toBeInTheDocument()
    expect(screen.queryByRole('alertdialog')).toBeNull()
  })

  it('Cancel leaves the session as it is', async () => {
    show(way, [NOTES])
    let asked = 0
    server.use(
      http.post('http://box.test/v1/triggers/notes/run', () => {
        asked++
        return HttpResponse.json(
          { detail: 'x', code: 'owner_wrote', session_id: 'builder', owner_wrote_at: at(14, 10).toISOString(), only_activity: true },
          { status: 409 },
        )
      }),
    )
    const box = await sheet(way)
    fireEvent.click(await within(box).findByRole('button', { name: 'Run now' }))
    const ask = await screen.findByRole('alertdialog')
    expect(ask).toHaveTextContent('builder was last active 10 minutes ago. Start it fresh now?')
    fireEvent.click(within(ask).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(asked).toBe(1)
  })

  it('Pause goes to its hub; New has this session chosen', async () => {
    const hub = show(way, [CI])
    const box = await sheet(way)
    fireEvent.click(await within(box).findByRole('button', { name: 'Pause' }))
    await waitFor(() => expect(hub.sent.map(([what]) => what)).toEqual(['PATCH /v1/triggers/check-ci']))
    fireEvent.click(within(box).getByRole('button', { name: 'New' }))
    const form = await screen.findByRole('dialog', { name: 'New trigger' })
    await within(form).findByRole('option', { name: 'builder · shop' })
    expect(within(form).getByRole('combobox', { name: 'Session' })).toHaveValue('builder')
  })

  it('Delete asks first, and Cancel keeps it', async () => {
    const hub = show(way, [CI])
    const box = await sheet(way)
    const ask = async () => {
      fireEvent.click(await within(box).findByRole('button', { name: 'Delete check-ci' }))
      return screen.findByRole('alertdialog', { name: 'Delete check-ci?' })
    }
    fireEvent.click(within(await ask()).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    expect(hub.sent).toEqual([])
    fireEvent.click(within(await ask()).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(hub.sent.map(([what]) => what)).toEqual(['DELETE /v1/triggers/check-ci']))
  })

  it('its name opens it, with Edit', async () => {
    show(way, [CI])
    fireEvent.click(await within(await sheet(way)).findByText('check-ci'))
    expect(within(await screen.findByRole('dialog', { name: 'check-ci' })).getByRole('button', { name: 'Edit' })).toBeInTheDocument()
  })
})

it('what it sets off elsewhere stands under its own, by what it does; a tap opens it', async () => {
  const on = (sessions: string[], what: 'finished' | 'failed') => ({ events: { sessions, project: null, on: [what] } })
  show('menu', [
    byEvents('next-piece', { session_id: 'planner', action: { kind: 'deliver', to: 'planner' } }, on(['builder'], 'finished')),
    byEvents('tell-me', { session_id: null, action: { kind: 'notify' } }, on(['builder'], 'finished')),
    byEvents('mend-it', { session_id: 'keeper', action: { kind: 'deliver', to: 'keeper' }, enabled: false }, on(['builder'], 'failed')),
  ])
  const box = await sheet('menu')
  const rows = (name: string) => within(within(box).getByRole('region', { name })).getAllByRole('button').map((b) => b.textContent) // prettier-ignore
  await within(box).findByText('next-piece')
  expect(rows('When builder finishes')).toEqual(['next-piecewakes planner', 'tell-mea push to you'])
  expect(rows('When builder fails')).toEqual(['mend-itwakes keeper · paused'])
  expect(within(box).queryByText('No triggers yet')).toBeNull() // it has some, if none of its own
  fireEvent.click(within(box).getByText('next-piece'))
  expect(await screen.findByRole('dialog', { name: 'next-piece' })).toBeInTheDocument()
})

it('one slowed down says so beside Full pace, in the words of the list; the others nothing', async () => {
  const slowed = { gap: 600, runs: 50, next_from: at(14, 26).toISOString() } as const
  const to = { session_id: 'builder', action: { kind: 'deliver', to: 'builder' } } as const
  show('menu', [byEvents('next-piece', { ...to, slowed }), byEvents('review-it', to)])
  const box = await sheet('menu')
  const own = async (name: string) => (await within(box).findByText(name)).closest('li')!
  expect(await own('next-piece')).toHaveTextContent('slowed down: 50 runs without you · next from 14:26')
  expect(within(await own('next-piece')).getByRole('button', { name: 'Full pace' })).toBeInTheDocument()
  expect(await own('review-it')).not.toHaveTextContent('slowed')
})

it('none: the sheet offers only New', async () => {
  show('menu', [])
  const box = await sheet('menu')
  expect(within(box).getByText('No triggers yet')).toBeInTheDocument()
  expect(await within(box).findByText(ASK)).toBeInTheDocument()
  expect(within(box).getAllByRole('button').map((b) => b.textContent || b.getAttribute('aria-label'))).toEqual([' New', 'Close']) // prettier-ignore
})

it.each([
  ['of Remote Control', { source: 'remote_control' }],
  ['adopted', { source: 'adopted' }],
  ['a sign-in', { source: 'launched', login_terminal: true }],
  ['archived', { source: 'launched', archived_at: NOW.toISOString() }],
] as [string, Partial<Session>][])('none, and its session is %s: nothing about asking its agent', async (_, more) => {
  const Wrapper = wrapper()
  const hub = fakeHub('box', { sessions: [session('builder', more)] })
  const Seen = () => <p>{useSession(hub.id, 'builder').session ? 'session read' : ''}</p>
  render(
    <Wrapper>
      <Menu daemonId={hub.id} />
      <Seen />
    </Wrapper>,
  )
  await screen.findByText('session read')
  await waitFor(() => expect(hub.reads()).toBeGreaterThan(0)) // its hub has timers
  expect(screen.getByText('No triggers yet')).toBeInTheDocument()
  expect(screen.queryByText(ASK)).toBeNull()
})

it('the clock: the next time, and how many beside it; none where no timer will go off', async () => {
  show('badge', [CI, DEPLOY, OVER])
  expect(await screen.findByRole('button', { name: 'Next run in 4 min: check-ci' })).toHaveTextContent('4 min· 2')
})

it('no clock for one from outside, or paused by the owner', async () => {
  const hub = show('badge', [outside('a'), timer('b', { enabled: false, paused_by: 'owner' })])
  await waitFor(() => expect(hub.reads()).toBeGreaterThan(0))
  expect(screen.getByText('no clock')).toBeInTheDocument()
})

it('keeps the last time while the next is not told', async () => {
  const hub = show('badge', [CI])
  const clock = await screen.findByRole('button', { name: /^Next run/ })
  hub.triggers = [{ ...CI, plan: { ...CI.plan!, next_at: null }, last_run: run(8, at(14, 14)) }]
  const reads = hub.reads()
  fireEvent.click(clock)
  fireEvent.click(await screen.findByRole('button', { name: 'Pause' })) // what is done reads the list again
  await waitFor(() => expect(hub.reads()).toBeGreaterThan(reads))
  await waitFor(() => expect(clock).toHaveTextContent('4 min'))
})

it('the last timer paused in the sheet: the sheet stays, the clock goes once it is closed', async () => {
  const hub = show('badge', [CI])
  const box = await sheet('badge')
  hub.triggers = [{ ...CI, enabled: false, paused_by: 'owner', plan: { ...CI.plan!, next_at: null } }]
  fireEvent.click(within(box).getByRole('button', { name: 'Pause' }))
  expect(await within(box).findByRole('button', { name: 'Resume' })).toBeInTheDocument()
  fireEvent.keyDown(box, { key: 'Escape' })
  expect(await screen.findByText('no clock')).toBeInTheDocument()
})
