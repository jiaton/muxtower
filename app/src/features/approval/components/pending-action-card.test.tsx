import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Continues, PendingAction } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { PendingActionCard } from './pending-action-card'
import { QuickApproval } from './quick-approval'
import { promptArmed } from '@/test/prompt-armed'
import { drawRowRequests, routed } from '@/test/row-requests'

afterEach(() => vi.restoreAllMocks())

it.each([
  ['1', 'Yes, and use auto mode'],
  ['2', 'Yes, manually approve edits'],
])('a plan: the choice the daemon recommends (%s) stands out in the card, and is what the list row approves', async (key, label) => {
  const picked: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, async ({ request }) => {
      picked.push(await request.json())
      return HttpResponse.json({ session_id: 's1', state: 'plan_review', option: key })
    }),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
  )
  const plan: PendingAction = {
    state: 'plan_review',
    tool_name: null,
    detail: 'Move the payments client to its own module.',
    recommended: key,
    questions: [],
    options: [
      { key: '1', label: 'Yes, and use auto mode' },
      { key: '2', label: 'Yes, manually approve edits' },
      { key: '3', label: 'Tell Claude what to change' },
    ],
  }
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const card = render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={plan} />
    </Wrapper>,
  )
  const choices = screen.getAllByRole('button').filter((b) => /Yes|Tell Claude/.test(b.textContent ?? ''))
  expect(choices).toHaveLength(3)
  expect(choices.filter((b) => b.className.includes('bg-success')).map((b) => b.textContent)).toEqual([expect.stringContaining(label)])
  card.unmount()
  drawRowRequests()
  render(<Wrapper>{routed(() => <QuickApproval daemonId={id} sessionId="s1" pending={plan} />).page}</Wrapper>)
  fireEvent.click(await screen.findByRole('button', { name: label }))
  await waitFor(() => expect(picked).toEqual([expect.objectContaining({ option: key })]))
})

const held: PendingAction = {
  state: 'needs_permission',
  kind: 'peer_message',
  sender: 'builder-7',
  detail: 'Please rerun the lint step\nand tell me what fails.',
  tool_name: null,
  recommended: null,
  questions: [],
  options: [
    { key: '1', label: 'Deny — drop it and tell the sender it was declined' },
    { key: '2', label: 'Deliver this message to Claude' },
  ],
}

it('a message held from another session: who sent it, what it says, Deliver and Deny, no default', async () => {
  const picked: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, async ({ request }) => {
      picked.push(await request.json())
      return HttpResponse.json({ session_id: 's1', state: 'needs_permission', option: '2' })
    }),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
  )
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={held} />
    </Wrapper>,
  )
  expect(screen.getByText('Message from builder-7')).toBeInTheDocument()
  expect(screen.getByText(/Please rerun the lint step/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Deny \(Esc\)/ })).toBeNull() // its own Deny, not Esc
  expect(screen.getAllByRole('button').map((b) => b.textContent?.trim())).toEqual(['Deliver', 'Deny'])
  fireEvent.click(screen.getByRole('button', { name: 'Deliver' }))
  await waitFor(() => expect(picked).toEqual([{ option: '2', expected: null }]))
})

it('a trust prompt with no recommended choice: no option stands out, and the list row offers no quick approve', () => {
  const trust: PendingAction = {
    state: 'needs_trust',
    detail: '/srv/acme/plan-the-launch',
    tool_name: null,
    recommended: null, // the daemon never recommends trusting
    questions: [],
    options: [
      { key: '1', label: 'No, exit' },
      { key: '2', label: 'Yes, I trust this folder' },
    ],
  }
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={trust} />
      <div data-testid="row">
        <QuickApproval daemonId={id} sessionId="s1" pending={trust} />
      </div>
    </Wrapper>,
  )
  for (const label of ['No, exit', 'Yes, I trust this folder']) {
    const option = screen.getByRole('button', { name: label })
    expect(option.className).not.toContain('bg-success') // the recommended choice's colour
    expect(option.querySelector('svg')).toBeNull() // nor its tick
  }
  expect(screen.getByTestId('row')).toBeEmptyDOMElement()
})

it('a trust prompt muxtower left to the owner says why, with the choices as on screen', () => {
  const trust: PendingAction = {
    state: 'needs_trust',
    detail: '/home/dev/trees/acme-web-fix',
    tool_name: null,
    recommended: null,
    questions: [],
    note: 'Not trusted for you: .claude/settings.json differs from the team folder’s',
    options: [
      { key: '1', label: 'No, exit' },
      { key: '2', label: 'Yes, I trust this folder' },
    ],
  }
  const { id } = addDaemon()
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={trust} />
    </Wrapper>,
  )
  expect(screen.getByText('Not trusted for you: .claude/settings.json differs from the team folder’s')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Yes, I trust this folder/ })).toBeInTheDocument()
})

describe('a list of choices that goes on in the terminal', () => {
  const part: PendingAction = {
    state: 'needs_permission',
    detail: 'npm test',
    tool_name: 'Bash',
    recommended: null,
    questions: [],
    more_choices: true,
    options: [
      { key: '4', label: 'Yes' },
      { key: '5', label: 'Yes, for this folder' },
    ],
  }
  const LINE = 'More choices in the terminal'
  const show = (pending: PendingAction) => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} />
        {
          routed(() => (
            <div data-testid="row">
              <QuickApproval daemonId={id} sessionId="s1" pending={pending} />
            </div>
          )).page
        }
      </Wrapper>,
    )
  }

  it('says so under the choices it shows, which can be picked by their own key', async () => {
    const picked: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, async ({ request }) => {
        picked.push(await request.json())
        return HttpResponse.json({ session_id: 's1', state: 'needs_permission', option: '5' })
      }),
      http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    )
    show(part)
    const last = screen.getByRole('button', { name: /Yes, for this folder/ })
    expect(last.compareDocumentPosition(screen.getByText(LINE)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(last)
    await waitFor(() => expect(picked).toEqual([{ option: '5', expected: null }]))
  })

  it('is never approved from the list row, whatever is recommended', async () => {
    show({ ...part, recommended: '4' })
    expect(await screen.findByTestId('row')).toBeEmptyDOMElement()
  })

  it('with none it could read, sends the owner to the screen instead of waiting for them', () => {
    show({ ...part, options: [] })
    expect(screen.getByText('Answer it on the screen, with the keys there.')).toBeInTheDocument()
    expect(screen.queryByText(LINE)).toBeNull()
  })

  it.each([
    ['null', null],
    ['no such field', undefined],
  ])('says nothing for an older daemon (%s)', async (_, more_choices) => {
    show({ ...part, recommended: '4', more_choices })
    expect(screen.queryByText(LINE)).toBeNull()
    expect(await screen.findByTestId('row')).not.toBeEmptyDOMElement()
  })
})

describe('a usage limit the agent shows', () => {
  const NOW = Date.parse('2026-12-20T20:11:00Z')
  const quota: PendingAction = {
    state: 'needs_answer',
    kind: 'dialog',
    detail: 'Quota limit reached  (Example Starter Quota)',
    tool_name: null,
    recommended: null,
    questions: [],
    options: [
      { key: '1', label: 'Upgrade your plan · Higher rate limits and faster quota refreshes' },
      { key: '2', label: 'Switch model · Continue with another available model (/model)' },
      { key: '3', label: 'Not now · Wait until quota resets Dec 21 at 10:11 PM' },
    ],
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(NOW)
  })
  afterEach(() => vi.useRealTimers())

  function show(pending: PendingAction, continues?: Continues) {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} continues={continues} agent="Antigravity CLI" />
      </Wrapper>,
    )
  }

  it('says when it resets, under its three choices, none recommended', () => {
    show({ ...quota, resets_at: new Date(NOW + 2 * 3_600_000).toISOString() })
    expect(screen.getByText(/^Resets in 2h 00m · /)).toBeInTheDocument()
    for (const label of ['Upgrade your plan', 'Switch model', 'Not now'])
      expect(screen.getByRole('button', { name: new RegExp(`^${label} · `) })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Upgrade/ })?.querySelector('svg')).toBeNull()
  })

  it('the banner alone (an error, no choices): its message and when it resets', () => {
    const banner = "You've reached your Example Starter Quota quota limit. Resets Dec 21 at 10:11 PM."
    show({ ...quota, state: 'error', kind: null, options: [], detail: banner, resets_at: new Date(NOW + 90 * 60_000).toISOString() })
    expect(screen.getByText(banner)).toBeInTheDocument()
    expect(screen.getByText(/^Resets in 1h 30m · /)).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull() // nothing to choose, nothing to deny
    expect(screen.queryByText(/Waiting for the choices/)).toBeNull()
  })

  it('a failed turn offers Try again, and says what it did', async () => {
    let held = true
    server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/retry`, () => HttpResponse.json({ held })))
    const failed = { ...quota, state: 'error', kind: null, options: [], detail: 'Slow down.' } as PendingAction
    show({ ...failed, error: { kind: 'rate_limited', since: new Date(NOW).toISOString() } })
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('The next one waiting goes once its message box is empty.')).toBeInTheDocument()
    held = false
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/^Nothing is waiting for it/)).toBeInTheDocument()
  })

  it.each([
    [false, false, 'It has not continued. Send a message to go on.'],
    [true, false, 'It has not continued. Send a message to go on.'],
    [true, true, 'Its computer is offline, so it may have continued or not.'],
  ])('a usage limit that is over, not gone on; a task waits: %s, offline: %s', (holds, unseen, says) => {
    const error = { kind: 'usage_limit', since: new Date(NOW).toISOString() } as const
    const failed: PendingAction = { ...quota, state: 'error', kind: null, options: [], detail: 'Limit hit.', error }
    show(failed, { state: 'over', by: 'agent', at: new Date(NOW - 60_000).toISOString(), unseen, holds })
    expect(screen.getByText(says)).toBeInTheDocument()
    expect(screen.queryByText('Limit hit.')).toBeNull()
    expect(screen.queryAllByRole('button', { name: 'Try again' })).toHaveLength(holds && !unseen ? 1 : 0)
  })

  it('says nothing when the reset is not said, from an older daemon, or has passed', () => {
    show(quota)
    show({ ...quota, resets_at: null })
    show({ ...quota, resets_at: new Date(NOW - 60_000).toISOString() })
    show({ ...quota, resets_at: 'not a time' })
    expect(screen.queryByText(/^Resets in/)).toBeNull()
  })
})

describe('docked (headed, by number)', () => {
  afterEach(() => vi.restoreAllMocks())
  const tool: PendingAction = {
    state: 'needs_permission',
    request_id: 'r1',
    tool_name: 'Bash',
    detail: 'npm test -- payments',
    recommended: '1',
    questions: [],
    options: [
      { key: '1', label: 'Yes' },
      { key: '2', label: "Yes, and don't ask again for npm test commands" },
      { key: '3', label: 'No, and tell Claude what to do differently' },
    ],
  }

  it('numbers its options, and a digit from the page picks one; the line above names the tool, so it does not', async () => {
    const picked: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, async ({ request }) => {
        picked.push(await request.json())
        return HttpResponse.json({ session_id: 's1', state: 'busy', option: '2' })
      }),
      http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    )
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={tool} headed byNumber />
      </Wrapper>,
    )
    expect(screen.queryByText('Bash')).toBeNull()
    expect(screen.getByRole('button', { name: /^Yes, and don't ask again/ }).getAttribute('aria-keyshortcuts')).toBe('2')
    fireEvent.keyDown(document.body, { key: '2' }) // as it appears: meant for what was there before
    promptArmed()
    fireEvent.keyDown(document.body, { key: '4' }) // no fourth option
    fireEvent.keyDown(document.body, { key: '2' })
    await waitFor(() => expect(picked).toEqual([{ option: '2', expected: 'r1' }]))
  })

  it('without byNumber, a digit does nothing', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    const approve = vi.fn()
    server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/approve`, () => (approve(), HttpResponse.json({}))))
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={tool} />
      </Wrapper>,
    )
    expect(screen.getByText('Bash')).toBeInTheDocument()
    promptArmed()
    fireEvent.keyDown(document.body, { key: '1' })
    expect(approve).not.toHaveBeenCalled()
  })
})

describe('the way out: beside Next or Submit, else a row of its own under the options', () => {
  const question = (label: string, multi = false) => ({
    question: `${label}?`, header: label, multi_select: multi, free_text: false, options: [{ label: 'Small' }, { label: 'Large' }],
  }) // prettier-ignore
  const base: PendingAction = {
    state: 'needs_answer',
    request_id: 'r1',
    tool_name: 'AskUserQuestion',
    recommended: null,
    questions: [],
    options: [],
  }
  const permission: PendingAction = {
    ...base,
    state: 'needs_permission',
    tool_name: 'Bash',
    recommended: '1',
    options: [
      { key: '1', label: 'Yes' },
      { key: '2', label: 'No, and say why' },
    ],
  }

  it.each<[string, PendingAction, string, RegExp, 'beside' | 'under']>([
    ['a permission', permission, 'Deny', /^No, and say why$/, 'under'],
    ['one question', { ...base, questions: [question('Size')] }, 'Cancel', /^Large$/, 'under'],
    [
      'a question read off the screen (its choices, no hook data)',
      { ...permission, state: 'needs_answer', tool_name: null },
      'Cancel',
      /^No, and say why$/,
      'under',
    ],
    ['one question, any answers', { ...base, questions: [question('Size', true)] }, 'Cancel', /^Submit answers$/, 'beside'],
    ['several questions', { ...base, questions: [question('Size'), question('Fruit')] }, 'Cancel', /^Next$/, 'beside'],
  ])('%s', async (_, pending, name, other, where) => {
    const denied: unknown[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/sessions/s1/deny`, async ({ request }) => {
        denied.push(await request.json())
        return HttpResponse.json({ session_id: 's1', state: 'busy', option: null })
      }),
      http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
    )
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={pending} headed byNumber />
      </Wrapper>,
    )
    const out = screen.getByRole('button', { name }) // its whole name: what it does is said apart, in its tooltip
    expect(out).toHaveAccessibleDescription(name === 'Deny' ? 'Refuses it' : 'Leaves it unanswered')
    const near = screen.getByRole('button', { name: other })
    expect(out.parentElement).toBe(near.parentElement)
    if (where === 'under') {
      expect(near.nextElementSibling).toBe(out) // the last row
      expect(out).not.toHaveAttribute('aria-keyshortcuts') // no option: no number picks it
      expect(out.textContent).toBe(name)
    }
    promptArmed()
    fireEvent.keyDown(document.body, { key: 'Escape' }) // a stray Esc on the page answers nothing
    fireEvent.click(out)
    await waitFor(() => expect(denied).toEqual([{ expected: 'r1' }]))
  })

  it('on the review of several questions, beside Submit answers', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...base, questions: [question('Size'), question('Fruit')] }} headed />
      </Wrapper>,
    )
    fireEvent.click(screen.getByRole('radio', { name: 'Submit' }))
    const submit = screen.getByRole('button', { name: 'Submit answers' })
    expect(screen.getByRole('button', { name: 'Cancel' }).parentElement).toBe(submit.parentElement)
  })

  it('with nothing to pick, on the line that says so', () => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    render(
      <Wrapper>
        <PendingActionCard daemonId={id} sessionId="s1" pending={{ ...base, takes_text: true }} headed />
      </Wrapper>,
    )
    const line = screen.getByText('Type your answer in the message box and send')
    expect(screen.getByRole('button', { name: 'Cancel' }).parentElement).toBe(line.parentElement)
  })
})

it.each([
  [
    'its choices',
    {
      options: [
        { key: '1', label: 'Yes, I trust this folder' },
        { key: '2', label: 'No, exit' },
      ],
    },
    null,
  ],
  ['no choices', { options: [] }, 'Answer it on the screen, with the keys there.'],
  ['a code to type', { options: [], takes_text: true, login: true }, 'Type the code in the message box and send'],
] as const)(
  'no key says no to it (%s): no Deny in the card nor the list row; an older daemon says nothing: there it is',
  (_, fields, said) => {
    const { id } = addDaemon()
    const Wrapper = wrapper()
    const show = (can_deny?: boolean) => {
      const pending = { state: 'needs_trust', recommended: '1', can_deny, ...fields } as unknown as PendingAction
      return render(
        <Wrapper>
          <PendingActionCard daemonId={id} sessionId="s1" pending={pending} />
          <QuickApproval daemonId={id} sessionId="s1" pending={pending} />
        </Wrapper>,
      )
    }
    const without = show(false)
    expect(screen.queryByRole('button', { name: /Deny|Cancel/ })).toBeNull()
    if (said) expect(screen.getByText(said)).toBeInTheDocument()
    without.unmount()
    show()
    expect(screen.getAllByRole('button', { name: /Deny|Cancel/ }).length).toBeGreaterThan(0)
  },
)

it('a request that is not all there says so under its text, and where the rest is; not beside the terminal that shows it', () => {
  const { id } = addDaemon()
  const Wrapper = wrapper()
  const pending: PendingAction = {
    state: 'needs_permission',
    tool_name: 'Bash',
    detail: 'make build && cd ..…',
    detail_left_out: 1234,
    recommended: '1',
    questions: [],
    options: [
      { key: '1', label: 'Yes' },
      { key: '2', label: 'No' },
    ],
  }
  const card = (more: { drawn?: boolean; onTerminal?: () => void }) => (
    <Wrapper>
      <PendingActionCard daemonId={id} sessionId="s1" pending={pending} {...more} />
    </Wrapper>
  )
  const { container, rerender } = render(card({ onTerminal: () => undefined }))
  expect(container.querySelector('pre')?.textContent).toBe('make build && cd… 1,234 characters not shown') // where it was cut
  expect(screen.getByText('1,234 characters are not shown. Read them in the terminal.')).toBeInTheDocument()
  rerender(card({}))
  expect(screen.getByText('1,234 characters are not shown.')).toBeInTheDocument()
  rerender(card({ drawn: true }))
  expect(container.textContent).not.toMatch(/not shown/)
})
