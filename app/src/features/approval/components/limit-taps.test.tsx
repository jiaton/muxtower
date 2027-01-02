import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { Continues, PendingAction } from '@/lib/api/types'
import { useDaemonSessions } from '@/features/sessions/api/use-sessions'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { LimitStrip } from './limit-strip'
import { PendingActionCard } from './pending-action-card'

// The hub as the brief has it: what is tapped goes with the failure it is for, and what came of it is in the list.
const NOW = new Date(2027, 0, 6, 14, 20).getTime()
const since = '2027-01-06T12:00:00.123456Z' // sent back as the very text it is
const ours: Continues = {
  state: 'offered', by: 'muxtower', at: new Date(2027, 0, 6, 15, 45).toISOString(), unseen: false, holds: false, why: null, taps: ['at'], failed_since: since,
} // prettier-ignore
const failed: PendingAction = {
  state: 'error', tool_name: null, detail: 'Limit hit.', recommended: null, questions: [], options: [], error: { kind: 'usage_limit', since },
} // prettier-ignore
const PATH = `${DAEMON_URL}/v1/sessions/s1/resume-after-limit`

let asked: string[]
let listed: number
/** What its next list waits for. */
let lists: Promise<void>
/** The hub's answer to each call, until told otherwise. */
let answer: () => Response | Promise<Response>

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  asked = []
  listed = 0
  lists = Promise.resolve()
  answer = () => HttpResponse.json({ ...ours, state: 'waits', taps: ['now', 'cancel'] })
  server.use(
    http.get(`${DAEMON_URL}/v1/sessions`, async () => {
      listed++
      await lists
      return HttpResponse.json([])
    }),
    http.post(PATH, async ({ request }) => {
      asked.push(`POST ${JSON.stringify(await request.json())}`)
      return answer()
    }),
    http.delete(PATH, ({ request }) => {
      asked.push(`DELETE ${new URL(request.url).searchParams.get('failed_since')}`)
      return answer()
    }),
  )
})
afterEach(() => vi.useRealTimers())

const onTerminal = vi.fn()
/** The card, or the quiet line, beside the list that is read again. */
async function show(of: Partial<Continues>) {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const continues = { ...ours, ...of }
  const List = () => {
    useDaemonSessions(id)
    return null
  }
  render(
    <Wrapper>
      <List />
      <PendingActionCard daemonId={id} sessionId="s1" pending={failed} continues={continues} onTerminal={onTerminal} />
      <LimitStrip daemonId={id} session={wholeSession({ id: 's1', name: 'writer', cwd: '/w', state: 'error', continues })} />
    </Wrapper>,
  )
  await waitFor(() => expect(listed).toBe(1))
}
const buttons = () => screen.queryAllByRole('button').map((b) => b.textContent?.trim())

it.each([
  ['offered, before the reset', { taps: ['at'] }, ['Resume at 15:45']],
  ['offered, after it', { taps: ['now'] }, ['Resume now']],
  ['blocked', { state: 'blocked', why: 'draft', taps: ['cancel'] }, ['Open terminal', 'Don’t continue']],
  ['blocked by a message held for it', { state: 'blocked', why: 'held', taps: ['cancel'] }, ['Don’t continue']],
  ['not known', { state: 'not_known', taps: [] }, ['Open terminal']],
  ['over', { state: 'over', taps: ['now'] }, ['Resume now']],
  ['over, and something waits to go in', { state: 'over', holds: true, taps: ['now'] }, ['Resume now', 'Try again']],
  ['over, its computer offline', { state: 'over', unseen: true, holds: true, taps: ['cancel'] }, ['Cancel']],
  ['late', { state: 'over', why: 'late', taps: ['now'] }, ['Resume now']],
  ['late, its computer offline', { state: 'over', why: 'late', unseen: true, taps: [] }, []],
  [
    'something still runs in it',
    { state: 'blocked', why: 'running', taps: ['now', 'cancel'] },
    ['Resume now', 'Open terminal', 'Don’t continue'],
  ],
  ['offered, and something still runs in it', { state: 'offered', why: 'running', taps: ['now'] }, ['Resume now', 'Open terminal']],
  ['over, and something still runs in it', { state: 'over', why: 'running', taps: ['now'] }, ['Resume now', 'Open terminal']],
  ['its line typed and not sent', { state: 'over', why: 'unsent', taps: [] }, ['Open terminal']],
  ['over, by its agent', { state: 'over', by: 'agent', taps: ['now'] }, ['Resume now']],
] as [string, Partial<Continues>, string[]][])('the card offers what the hub offers: %s', async (_, of, names) => {
  await show(of)
  expect(buttons()).toEqual(names)
  expect(screen.queryByText('Limit hit.')).toBeNull() // never by the agent's error
})

it.each([
  ['set', { state: 'waits', taps: ['cancel'] }, 'Usage limit. Continues at 15:45.', ['Cancel']],
  [
    'set, and its time has passed',
    { state: 'waits', at: new Date(NOW - 60_000).toISOString(), taps: ['now', 'cancel'] },
    'Usage limit. Continues soon.',
    ['Resume now', 'Cancel'],
  ],
  ['its line on the way', { state: 'typing', taps: [] }, 'Continuing…', []],
  ['by its agent', { state: 'waits', by: 'agent', taps: [] }, 'Usage limit. Continues by itself at 15:45.', []],
] as [string, Partial<Continues>, string, string[]][])('the quiet line: %s', async (_, of, says, names) => {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const session = wholeSession({ id: 's1', name: 'writer', cwd: '/w', state: 'error', continues: { ...ours, ...of } })
  render(
    <Wrapper>
      <LimitStrip daemonId={id} session={session} />
    </Wrapper>,
  )
  expect(screen.getByRole('status')).toHaveTextContent(says)
  expect(buttons()).toEqual(names)
})

it.each([
  ['its time has passed', -60_000],
  ['this clock is 10 s behind', 10_000],
  ['this clock is 3 min behind', 180_000],
])('Resume now while it is set, something still runs in it: said on a line of its own, above that tap (%s)', (_, ahead) => {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const at = new Date(NOW + ahead).toISOString()
  const due = { ...ours, state: 'waits', at, taps: ['now', 'cancel'] } as Continues
  const strip = (continues: Continues) => (
    <Wrapper>
      <LimitStrip daemonId={id} session={wholeSession({ id: 's1', name: 'writer', cwd: '/w', state: 'error', continues })} />
    </Wrapper>
  )
  const { rerender } = render(strip({ ...due, why: 'running' }))
  const said = screen.getByRole('status')
  expect(said).toHaveTextContent('Usage limit. Continues soon. Something still runs in this session. Look, then resume.')
  expect(said).toHaveClass('basis-full')
  expect(said.compareDocumentPosition(screen.getByRole('button', { name: 'Resume now' }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  rerender(strip(due))
  expect(screen.getByRole('status')).not.toHaveClass('basis-full')
  expect(screen.getByRole('status').textContent).toBe('Usage limit. Continues soon.')
})

it.each([
  ['muxtower', 'Usage limit. Continues soon.'],
  ['agent', 'Usage limit. Continues by itself at 14:21.'],
] as const)('its time passes while the line is there, by %s', async (by, says) => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
  vi.setSystemTime(NOW)
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const at = new Date(NOW + 60_000).toISOString()
  const continues = { ...ours, state: 'waits', by, at, taps: [] } as Continues
  render(
    <Wrapper>
      <LimitStrip daemonId={id} session={wholeSession({ id: 's1', name: 'writer', cwd: '/w', state: 'error', continues })} />
    </Wrapper>,
  )
  const line = screen.getByRole('status')
  act(() => void vi.advanceTimersByTime(45_000))
  expect(line).toHaveTextContent(/at 14:21\.$/)
  act(() => void vi.advanceTimersByTime(15_000))
  expect(line).toHaveTextContent(says)
})

it.each([
  ['Resume at 15:45', { taps: ['at'] }, `POST {"when":"reset","failed_since":"${since}"}`],
  ['Resume now', { taps: ['now'] }, `POST {"when":"now","failed_since":"${since}"}`],
  ['Don’t continue', { state: 'blocked', taps: ['cancel'] }, `DELETE ${since}`],
] as [string, Partial<Continues>, string][])('%s: one call, off until the answer and the list read again', async (name, of, call) => {
  let let_: () => void = () => {}
  answer = () => new Promise((r) => (let_ = () => r(HttpResponse.json(null))))
  await show(of)
  fireEvent.click(screen.getByRole('button', { name }))
  await waitFor(() => expect(asked).toEqual([call]))
  expect(screen.getByRole('button', { name })).toBeDisabled()
  fireEvent.click(screen.getByRole('button', { name }))
  let read: () => void = () => {}
  lists = new Promise((done) => (read = done))
  await act(async () => let_())
  await waitFor(() => expect(listed).toBe(2))
  expect(screen.getByRole('button', { name })).toBeDisabled() // answered, and the list not read yet
  read()
  await waitFor(() => expect(screen.getByRole('button', { name })).toBeEnabled())
  expect(asked).toEqual([call])
})

it('what takes it back has a border where it stands alone, and none beside another button', async () => {
  const border = (name: string) => screen.getByRole('button', { name }).classList.contains('border')
  await show({ state: 'blocked', why: 'held', taps: ['cancel'] })
  expect(border('Don’t continue')).toBe(true)
  cleanup()
  await show({ state: 'blocked', why: 'draft', taps: ['cancel'] })
  expect([border('Open terminal'), border('Don’t continue')]).toEqual([true, false])
})

it('a card that is no longer true: the list is read again, and no error is shown', async () => {
  answer = () => HttpResponse.json({ detail: 'its usage limit has changed', code: 'limit_changed' }, { status: 409 })
  await show({ taps: ['at'] })
  fireEvent.click(screen.getByRole('button', { name: 'Resume at 15:45' }))
  await waitFor(() => expect(listed).toBe(2))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Resume at 15:45' })).toBeEnabled())
  expect(screen.queryByText(/has changed/)).toBeNull()
})

it('any other refusal is said', async () => {
  answer = () => HttpResponse.json({ detail: 'its hub does this' }, { status: 409 })
  await show({ taps: ['at'] })
  fireEvent.click(screen.getByRole('button', { name: 'Resume at 15:45' }))
  expect(await screen.findByText('its hub does this')).toBeInTheDocument()
})

it('Open terminal shows it', async () => {
  await show({ state: 'not_known', taps: [] })
  fireEvent.click(screen.getByRole('button', { name: 'Open terminal' }))
  expect(onTerminal).toHaveBeenCalledOnce()
})
