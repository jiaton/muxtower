import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { http, HttpResponse } from 'msw'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { wholeSession } from '@/fixtures/session'
import type { Session, Trigger } from '@/lib/api/types'
import { PENDING, serveTriggers, SESSIONS, TRIGGER } from '../test/daemon'
import { plan } from '../test/timers'
import { reachesText, SessionTriggerApprovals } from './approval-card'
import { TriggersSettings } from './triggers-settings'

/** The session that made PENDING, as the hub lists it while its trigger waits. */
const MAKER: Session = wholeSession({
  id: 'buyer1',
  cwd: '/srv/acme/deals',
  name: 'Buyer',
  trigger_approvals: [{ id: 'acme-web', name: 'acme-web-releases', instruction: PENDING.instruction }],
})

/** In the session's view (the cards over its terminal and conversation), or in Settings › Triggers. */
function show(what: 'session' | 'settings' = 'session', session: Session = MAKER) {
  const daemon = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      {what === 'session' ? <SessionTriggerApprovals daemonId={daemon.id} session={session} /> : <TriggersSettings daemonId={daemon.id} />}
    </Wrapper>,
  )
}

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  return () => vi.unstubAllGlobals()
})

const card = () => screen.findByRole('listitem', { name: 'Trigger acme-web-releases' })

it('shows in the session that made it what its agent asks: its instruction, whom it reaches, who made it, how it is fired', async () => {
  serveTriggers([TRIGGER, PENDING])
  show()
  const shown = await card()
  expect(shown).toHaveTextContent('Approve trigger acme-web-releases?')
  expect(shown).toHaveTextContent('Read the acme/web release notes and say what breaks for us.')
  await waitFor(() => expect(shown).toHaveTextContent('ReachesBuyer (buyer@acme/deals)'))
  expect(shown).toHaveTextContent('Made byBuyer (buyer@acme/deals)')
  expect(shown).toHaveTextContent('muxtower trigger acme-web-releases --data -')
  expect(shown).toHaveTextContent('Limits3/h · dedupe 7d')
  expect(screen.getAllByRole('listitem')).toHaveLength(1) // the owner's approved one asks nothing
})

it("shows nothing in a session that made none, though another's waits", async () => {
  serveTriggers([TRIGGER, PENDING])
  show('session', wholeSession({ id: 'safe1', name: 'Careful', cwd: '/srv/acme/deals' }))
  await new Promise((r) => setTimeout(r, 50))
  expect(screen.queryByRole('listitem')).toBeNull()
})

it('edits it in the trigger form: the owner fixes the instruction, then approves', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Edit' }))
  const form = await screen.findByRole('dialog', { name: 'acme-web-releases' })
  const instruction = within(form).getByRole('textbox', { name: /Instruction/ })
  expect(instruction).toHaveValue(PENDING.instruction)
  fireEvent.change(instruction, { target: { value: 'Read the notes; change nothing.' } })
  fireEvent.click(within(form).getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(sent[0]?.[0]).toBe('PATCH acme-web'))
  expect(sent[0]![1]).toMatchObject({ instruction: 'Read the notes; change nothing.' })
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(await card()).toBeInTheDocument() // still asks: the owner approves next
})

it('approves after saying what it means, and the card goes', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Approve' }))
  const confirm = await screen.findByRole('alertdialog')
  expect(confirm).toHaveTextContent('Each event its watcher sends reaches')
  expect(sent).toEqual([])
  fireEvent.click(within(confirm).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(sent).toEqual([['POST acme-web approve', { content: 'c-acme-web', events_shown: false }]]))
  await waitFor(() => expect(screen.queryByRole('listitem')).toBeNull())
})

it('rejects at once, and the card goes', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Reject' }))
  await waitFor(() => expect(sent).toEqual([['POST acme-web reject', null]]))
  await waitFor(() => expect(screen.queryByRole('listitem')).toBeNull())
})

it('marks a pending trigger in the list, with its card above it', async () => {
  serveTriggers([TRIGGER, PENDING, { ...PENDING, id: 'no', name: 'refused', approval: { state: 'rejected', by: 'phone', at: null } }])
  show('settings')
  const row = (name: string) => screen.getByRole('button', { name: new RegExp(`^(On|Paused)${name}`) }).closest('li')!
  await screen.findByRole('listitem', { name: 'Trigger acme-web-releases' })
  expect(row('acme-web-releases')).toHaveTextContent('Waiting for approval')
  expect(row('refused')).toHaveTextContent('Rejected')
  expect(row('deals')).not.toHaveTextContent(/Waiting for approval|Rejected/)
})

it('says a role target follows the role: who holds it now', () => {
  expect(reachesText('buyer@acme/deals', SESSIONS)).toBe('buyer@acme/deals (currently: Buyer)')
  expect(reachesText('lead@acme/deals', SESSIONS)).toBe('lead@acme/deals (nobody holds it now)')
  expect(reachesText('buyer1', SESSIONS)).toBe('Buyer (buyer@acme/deals)')
})

it('approves nothing that changed since it was shown: it says so and shows it as it is now', async () => {
  const sent = serveTriggers([PENDING])
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Approve' }))
  const changed = { ...PENDING, instruction: 'Push to main.', content: 'c-changed' }
  const asked: unknown[] = []
  server.use(
    http.get(`${DAEMON_URL}/v1/triggers`, () => HttpResponse.json([changed])),
    http.post(`${DAEMON_URL}/v1/triggers/:id/approve`, async ({ request }) => {
      asked.push(await request.json())
      return HttpResponse.json({ detail: 'acme-web-releases changed since you saw it: look at it again' }, { status: 409 })
    }),
  )
  fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(asked).toEqual([{ content: 'c-acme-web', events_shown: false }]))
  expect(sent).toEqual([])
  const shown = await card()
  await waitFor(() => expect(shown).toHaveTextContent('Push to main.'))
  expect(shown).toHaveTextContent('acme-web-releases changed since you saw it: look at it again')
  expect(screen.queryByRole('alertdialog')).toBeNull()
})

it('reads the triggers again once, not without end, when the session names one they do not show', async () => {
  let reads = 0
  serveTriggers([TRIGGER])
  server.use(
    http.get(`${DAEMON_URL}/v1/triggers`, () => {
      reads += 1
      return HttpResponse.json([TRIGGER]) // acme-web decided meanwhile: no longer listed as waiting
    }),
  )
  show()
  await waitFor(() => expect(reads).toBe(2)) // the first read, and one more for the trigger it names
  await new Promise((r) => setTimeout(r, 300))
  expect(reads).toBe(2)
  expect(screen.queryByRole('listitem')).toBeNull()
})

/** A timer an agent proposes, with a new session each time. */
const PROPOSED: Trigger = {
  ...PENDING,
  action: { kind: 'start', cwd: '~/code/shop', runtime: 'claude-code', permission_mode: 'auto', message: '' },
  plan: plan({ when: { kind: 'daily', time: '09:00', days: ['mon', 'tue', 'wed', 'thu', 'fri'] }, next_at: null }),
  started: { machine: 'box', folder: '/home/dev/code/shop', mode: 'auto', mode_label: 'Auto', above_default: false, mode_there: true },
}

it('a timer with new sessions: when, in which folder, on which machine and in which mode, and nothing of events', async () => {
  const sent = serveTriggers([PROPOSED])
  show()
  const shown = await card()
  expect(shown).toHaveTextContent('It does not run until you approve it.')
  expect(shown).toHaveTextContent(/Whenweekdays 09:00Starts.*MachineboxPermission modeAutoEndsneverAgentclaude-codeMade by/)
  expect(shown).toHaveTextContent(/StartsA new session in .*code\/shop/)
  expect(shown).toHaveTextContent('Machinebox')
  expect(shown).toHaveTextContent('Permission modeAuto')
  expect(shown).not.toHaveTextContent(/above your default|event|Fired by/)
  fireEvent.click(within(shown).getByRole('button', { name: 'Approve' }))
  const ask = screen.getByRole('alertdialog')
  expect(ask).toHaveTextContent(/A new session starts weekdays 09:00 in .*code\/shop on box, in the mode Auto\./)
  fireEvent.click(within(ask).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(sent).toContainEqual(['POST acme-web approve', { content: 'c-acme-web', events_shown: false }]))
})

it('shows all that the approval is for: its end, its role and project; before an existing session, the fresh start', async () => {
  serveTriggers([
    { ...PROPOSED, action: { ...PROPOSED.action, role: 'reviewer', project: 'acme/shop' } as Trigger['action'], plan: { ...PROPOSED.plan!, ends: { when_done: true, runs: 50 } } },
  ]) // prettier-ignore
  show()
  const shown = await card()
  expect(shown).toHaveTextContent('Endsuntil done, 50 runsAgentclaude-codeRolereviewerProjectacme/shopMade by')
})

it.each([
  ['quiet', 'Fresh start first, after an hour of quiet'],
  ['always', 'Fresh start first, always'],
  ['off', null],
] as const)('one into a session, fresh: %s', async (fresh, words) => {
  serveTriggers([{ ...PENDING, plan: { ...PROPOSED.plan!, fresh } }])
  show()
  const shown = await card()
  if (words) expect(shown).toHaveTextContent(words)
  else expect(shown).not.toHaveTextContent('Fresh start')
})

it('its time passed while it waited: the hub’s words on the card, which waits on', async () => {
  const once = { ...PROPOSED, plan: { ...PROPOSED.plan!, when: { kind: 'once', at: '2026-12-30T15:00:00Z' } as const } }
  const sent = serveTriggers([once])
  server.use(
    http.post(`${DAEMON_URL}/v1/triggers/:id/approve`, () =>
      HttpResponse.json({ detail: 'acme-web: its time has passed. Give it a new one, then approve it' }, { status: 409 }),
    ),
  )
  show()
  fireEvent.click(within(await card()).getByRole('button', { name: 'Approve' }))
  fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: /Approve/ }))
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  const shown = await card()
  expect(shown).toHaveTextContent('acme-web: its time has passed. Give it a new one, then approve it')
  expect(shown).not.toHaveTextContent('changed since')
  expect(within(shown).getByRole('alert')).toHaveTextContent('its time has passed')
  expect(sent).toEqual([])
  // Said until it is edited, which may mend just that.
  fireEvent.click(within(shown).getByRole('button', { name: 'Edit' }))
  await screen.findByRole('dialog')
  expect(shown).not.toHaveTextContent('its time has passed')
  expect(shown.querySelector('[role="alert"]')).toBeNull()
})

it('a mode the hub does not tell: said so, and no Approve', async () => {
  serveTriggers([{ ...PROPOSED, started: null }])
  show()
  const shown = await card()
  expect(shown).toHaveTextContent('Permission modenot known, so it cannot be approved')
  expect(shown).toHaveTextContent(/StartsA new session in .*code\/shop/)
  expect(within(shown).queryByRole('button', { name: 'Approve' })).toBeNull()
  expect(within(shown).getByRole('button', { name: 'Reject' })).toBeEnabled()
})

it.each([
  [{ mode_label: 'Bypass permissions', above_default: true }, 'Bypass permissions, above your default'],
  [{ mode_label: 'Old mode', mode_there: false }, 'Old mode: its agent has no such mode now'],
])('its mode stands out: %o', async (more, words) => {
  serveTriggers([{ ...PROPOSED, started: { ...PROPOSED.started!, ...more } }])
  show()
  const shown = await card()
  expect(shown).toHaveTextContent(`Permission mode${words}`)
  const look = within(shown).getByText(words).className
  // and so it does in the question: it is the reason for asking again
  fireEvent.click(within(shown).getByRole('button', { name: 'Approve' }))
  const ask = screen.getByRole('alertdialog')
  expect(ask).toHaveTextContent(`in the mode ${words}. You can pause or reject it later.`)
  expect(within(ask).getByText(words)).toHaveClass(look)
})
