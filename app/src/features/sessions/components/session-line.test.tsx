import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import type { SessionEntry } from '../model/facets'
import { rowOf } from '../model/list'
import { useListPrefs } from '../store'
import { RowView } from './session-tree'

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const entry = (id: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `d1/${id}`,
  daemon,
  session: { id, name: id, runtime: 'claude-code', cwd: '/home/me/web', source: 'launched', machine: 'nas', state: 'idle', notify: 'all', team_role: 'worker', capabilities: {}, updated_at: '2026-12-20T10:00:00Z', ...over } as unknown as Session,
}) // prettier-ignore
beforeEach(() => useListPrefs.setState({ collapsed: [] }))

async function show(one: SessionEntry, held: { sideChats?: SessionEntry[]; forks?: SessionEntry[] } = {}, selectedKey?: string) {
  const maps = {
    sideChats: held.sideChats && new Map([[one.key, held.sideChats]]),
    forks: held.forks && new Map([[one.key, held.forks]]),
  }
  const Row = () => {
    const collapsed = useListPrefs((s) => s.collapsed)
    return (
      <RowView
        node={rowOf(one, maps, collapsed)}
        selectedKey={selectedKey}
        context={{ oneLine: true }}
        extra={() => <button type="button">Allow</button>}
      />
    )
  }
  const router = createRouter({ routeTree: createRootRoute({ component: Row }), history: createMemoryHistory() })
  const Wrapper = wrapper()
  const { container } = render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await screen.findAllByRole('link')
  return container
}

const asking = {
  needs_attention: true,
  state: 'needs_permission',
  pending: { tool_name: 'Bash', detail: 'npm test' },
} as unknown as Partial<Session>

it('a session that waits for an approval says what it asks, with no button that answers; open, it is a full row', async () => {
  const container = await show(entry('api', asking))
  expect(container.querySelector('[data-asks]')).toHaveTextContent('Bash: npm test')
  expect(screen.queryByRole('button', { name: 'Allow' })).toBeNull()
  expect(screen.getByRole('link', { name: 'api' })).toHaveAttribute('href', '/d/d1/s/api')
})

it('the open one is a full row, with its buttons', async () => {
  const container = await show(entry('api', asking), {}, 'd1/api')
  expect(container.querySelector('[data-one-line]')).toBeNull()
  expect(screen.getByRole('button', { name: 'Allow' })).toBeInTheDocument()
})

it('says how many side chats and forks it holds, and shows or hides them; beside both there is no role', async () => {
  const chats = [entry('c1', { side_chat: true, last_message: 'Which index?', unread: true }), entry('c2', { side_chat: true })]
  const container = await show(entry('api'), { sideChats: chats, forks: [entry('f1')] })
  expect(container.querySelectorAll('[data-row="d1/api"] [data-line-note]')).toHaveLength(0)
  expect(container.querySelectorAll('[data-row="d1/f1"] [data-line-note]')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: '2 side chats, 1 unread, show' }))
  expect(screen.getByRole('link', { name: /Which index/ })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '2 side chats, 1 unread, hide' }))
  expect(screen.queryByRole('link', { name: /Which index/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: '1 fork, hide' }))
  expect(await screen.findByRole('button', { name: '1 fork, show' })).toBeInTheDocument()
})

it('a side chat open: the session that holds it is the full row, the chat marked in it', async () => {
  const container = await show(entry('api'), { sideChats: [entry('c1', { side_chat: true, last_message: 'Which index?' })] }, 'd1/c1')
  expect(container.querySelector('[data-one-line]')).toBeNull()
  expect(screen.getByRole('link', { name: /Which index/ })).toHaveAttribute('aria-current', 'page')
})

it('its menu opens on a right click, as a full row’s does', async () => {
  await show(entry('api'))
  fireEvent.contextMenu(screen.getByRole('link', { name: 'api' }), { clientX: 40, clientY: 12 })
  expect(await screen.findByRole('menuitem', { name: /Pin/ })).toBeInTheDocument()
})
