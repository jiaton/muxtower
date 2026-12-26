import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { create } from 'zustand'
import { beforeEach, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { followTab, useListFollow } from '../follow-store'
import type { SessionEntry } from '../model/facets'
import type { Group } from '../model/query'
import { useListPrefs } from '../store'
import { SessionList } from './session-list'

// The list goes to a chosen tab's session: its rows stay as they are.

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const entry = (id: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `d1/${id}`,
  daemon,
  session: {
    id, name: id, runtime: 'claude-code', cwd: '/home/me/web', source: 'launched', machine: 'nas', state: 'idle', notify: 'all',
    team_role: 'worker', capabilities: {}, last_message: `${id} is done`, updated_at: '2026-12-20T10:00:00Z', ...over,
  } as unknown as Session,
}) // prettier-ignore

const asking = {
  needs_attention: true,
  state: 'needs_permission',
  pending: { tool_name: 'Bash', detail: 'npm test' },
} as unknown as Partial<Session>
const team: Group = {
  key: 'project:acme/web',
  label: 'acme/web',
  kind: 'project',
  implies: {},
  entries: [entry('api', asking), entry('docs'), entry('plan')],
}
const held = {
  sideChats: new Map([['d1/docs', [entry('chat', { side_chat: true, last_message: 'Which index?' })]]]),
  forks: new Map([['d1/docs', [entry('fork', { fork_of: 'docs' })]]]),
}

const useOpen = create<{ key: string }>()(() => ({ key: 'd1/elsewhere' }))
beforeEach(() => {
  useListPrefs.setState({ collapsed: [] })
  useListFollow.setState({ key: null, pending: false, aside: null })
  useOpen.setState({ key: 'd1/elsewhere' })
})

async function show() {
  const List = () => {
    const open = useOpen((s) => s.key)
    const chosen = useListFollow((s) => s.key === open)
    return (
      <div style={{ overflowY: 'auto' }}>
        <SessionList
          groups={[team]}
          held={held}
          selectedKey={open}
          follow={{ chosen }}
          extra={({ session }) => (session.needs_attention ? <button type="button">Allow</button> : null)}
        />
      </div>
    )
  }
  const router = createRouter({ routeTree: createRootRoute({ component: List }), history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await screen.findByText('api')
}
const row = (id: string) => document.querySelector<HTMLElement>(`[data-row="d1/${id}"]`)!
const drawn = () => Object.fromEntries(['api', 'docs', 'fork', 'plan'].map((id) => [id, row(id).outerHTML]))
const choose = (id: string) =>
  act(() => {
    followTab(`d1/${id}`, {}, true)
    useOpen.setState({ key: `d1/${id}` })
  })

it('changes no row of the chosen tab’s project but the open one’s look', async () => {
  await show()
  fireEvent.click(within(row('docs')).getByRole('button', { name: /1 side chat/ }))
  const before = drawn()
  choose('plan')
  expect(useListFollow.getState().pending).toBe(false) // the list went there
  const after = drawn()
  expect({ ...after, plan: before.plan }).toEqual(before)
  expect(within(row('plan')).getByRole('link')).toHaveAttribute('aria-current', 'page')
  expect(within(row('api')).getByRole('button', { name: 'Allow' })).toBeInTheDocument()
  // And back: a click in the list, no tab.
  act(() => useOpen.setState({ key: 'd1/elsewhere' }))
  expect(drawn()).toEqual(before)
})
