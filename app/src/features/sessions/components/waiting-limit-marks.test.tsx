import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { StatusIcon } from '@/components/ui/status-icon'
import { stateInk } from '@/components/ui/intents'
import { markState } from '@/lib/continues'
import { useMentionSource } from '@/features/mentions/hooks/use-mention-source'
import { wrapper } from '@/test/render'
import { SessionRow } from './session-row'
import { TeamMembers } from './team-members'

// Wherever a session's state is named or coloured: at a usage limit its agent goes on from by itself, it is at rest, no error;
// once that is over and it has not gone on, it needs the owner, in amber with the mark of an error, which stays red.
const continues = { state: 'waits', by: 'agent', at: '2026-11-02T15:45:00Z', unseen: false, holds: false } as const
const limited = wholeSession({
  id: 's1', name: 'Upload worker', project: 'acme/shop', cwd: '/work', state: 'error', needs_attention: true, needs_you: false, continues,
}) // prettier-ignore
const failed = { ...limited, id: 's2', name: 'Price table', needs_you: true, continues: null }

const over = { ...limited, id: 's3', name: 'Mail digest', needs_you: true, continues: { ...continues, state: 'over' } } as typeof limited
const offline = { ...over, needs_attention: false, offline: true, continues: { ...over.continues!, unseen: true } } // as the hub sends it
const blocked = {
  ...over, id: 's4', name: 'Map tiles', continues: { ...continues, by: 'muxtower', state: 'blocked', why: 'draft' },
} as typeof limited // prettier-ignore
const resting = wholeSession({ id: 's5', name: 'Release notes', project: 'acme/shop', cwd: '/work' })

beforeEach(() => localStorage.clear())

function show(children: ReactNode) {
  const root = createRootRoute({ component: () => <>{children}</> })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={createRouter({ routeTree: root, history: createMemoryHistory() })} />
    </Wrapper>,
  )
}

it('a team’s members', async () => {
  show(<TeamMembers daemonId="d1" members={[limited, failed]} onOpen={() => {}} />)
  expect(await screen.findByRole('button', { name: /Upload worker/ })).toHaveTextContent(/idle$/)
  expect(screen.getByRole('button', { name: /Price table/ })).toHaveTextContent(/error$/)
})

it('the sessions `@` offers', async () => {
  const me = wholeSession({ id: 'me', name: 'Lead', project: 'acme/shop', cwd: '/work' })
  const { result } = renderHook(() => useMentionSource('d1', me, [me, limited]))
  const rows = result.current!.rows('upload', null as never)
  show(rows.map((r) => <div key={r.key ?? r.group}>{r.label}</div>))
  expect(await screen.findByText('Upload worker')).toBeInTheDocument()
  expect(screen.getByLabelText('idle')).toBeInTheDocument()
})

it.each([
  ['waits', limited, 'Idle', 'bg-state-idle', false],
  ['over', over, 'Needs you', 'bg-state-permission-mark', true],
  ['over, its computer offline', offline, 'Needs you', 'bg-state-permission-mark', true],
  ['a failed turn, a usage limit without `continues` too', failed, 'Error', 'bg-state-error', true],
])('the square on a row: %s', async (_, session, label, ground, alert) => {
  const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' }
  show(<SessionRow entry={{ key: `d1/${session.id}`, daemon, session }} />)
  const square = await screen.findByRole('img', { name: label })
  expect(square).toHaveClass(ground)
  expect(square.querySelectorAll('circle')).toHaveLength(alert ? 1 : 0) // the "!", not the lock (which has none)
  expect(square.querySelector('rect')).toBeNull()
})

// In fewer words where its line is narrow. Each such container is laid out by itself, and a long list with one in every row
// takes that much longer to fold and unfold.
it.each([
  ['waits', limited, true],
  ['over', over, true],
  ['something in the way of its resume', blocked, true],
  ['a failed turn', failed, false],
  ['no limit and no failure', resting, false],
])('only the line of a row at a usage limit is a container of its own: %s', async (_, session, contains) => {
  const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' }
  show(<SessionRow entry={{ key: `d1/${session.id}`, daemon, session }} />)
  await screen.findByText(session.name)
  expect(document.querySelector('[data-row-line="said"]')!.classList.contains('@container')).toBe(contains)
})

it.each([
  ['over', over, 'Needs you', stateInk.needs_permission],
  ['a failed turn', failed, 'Error', stateInk.error],
])('the icon of its state (a tab, a side chat, the palette, its card): %s', (_, session, label, ink) => {
  show(<StatusIcon state={markState(session)} />)
  return screen.findByRole('img', { name: label }).then((icon) => {
    expect(icon).toHaveClass(...ink.split(' '))
    expect(icon).toHaveClass('lucide-circle-alert')
  })
})

it('a team’s members, once it is over', async () => {
  show(<TeamMembers daemonId="d1" members={[over]} onOpen={() => {}} />)
  const member = await screen.findByRole('button', { name: /Mail digest/ })
  expect(member).toHaveTextContent(/needs you$/)
  expect(member.querySelector('.bg-state-permission')).not.toBeNull()
})
