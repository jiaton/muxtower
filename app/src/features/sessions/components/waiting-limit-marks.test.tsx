import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import { useMentionSource } from '@/features/mentions/hooks/use-mention-source'
import { wrapper } from '@/test/render'
import { TeamMembers } from './team-members'

// Wherever a session's state is named or coloured apart from its row and header: at a usage limit its agent goes on from by
// itself, it is at rest, no error.
const continues = { state: 'waits', by: 'agent', at: '2026-11-02T15:45:00Z', unseen: false, holds: false } as const
const limited = wholeSession({
  id: 's1', name: 'Upload worker', project: 'acme/shop', cwd: '/work', state: 'error', needs_attention: true, needs_you: false, continues,
}) // prettier-ignore
const failed = { ...limited, id: 's2', name: 'Price table', needs_you: true, continues: null }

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
