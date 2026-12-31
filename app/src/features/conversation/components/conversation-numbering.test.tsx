import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useTeamOpen } from '../team-open'
import { ConversationView } from './conversation-view'

const at = '2026-11-16T10:00:00Z'
const tool = (seq: number, text: string): ConversationItem => ({ seq, kind: 'tool', tool_name: 'Bash', text, status: 'done', at })
const task = (seq: number): ConversationItem => {
  const head = '[muxtower task from docs (reviews) · s-docs] '
  return { seq, kind: 'prompt', text: `${head}Review the draft`, at, team: { via: 'task', name: 'docs', role: 'reviews', session_id: 's-docs', body_at: head.length, kind: 'teammate' } }
} // prettier-ignore

beforeEach(() => {
  useTeamOpen.setState({ open: [] })
  Element.prototype.scrollTo = vi.fn()
})

// The same number under another numbering is another item: nothing opened or kept for the one goes to the other.
it('does not open a tool run or a team group that has the number of one opened before', () => {
  const source = { daemonId: 'd1', sessionId: 's1' }
  const before: ConversationItem[] = [
    tool(1, 'make check'),
    { seq: 2, kind: 'reply', text: 'Checked.', at },
    task(3),
    { seq: 4, kind: 'reply', text: 'Reviewed.', at },
  ]
  const after: ConversationItem[] = [tool(1, 'make wheel'), { seq: 2, kind: 'reply', text: 'Built.', at }, task(3), { seq: 4, kind: 'reply', text: 'Read.', at }] // prettier-ignore
  const { rerender } = render(<ConversationView items={before} source={{ ...source, numbering: 'first' }} />, { wrapper: wrapper() })
  const open = () => screen.getAllByRole('button', { expanded: true }).length
  fireEvent.click(screen.getByRole('button', { name: /^1 message/ }))
  fireEvent.click(screen.getAllByRole('button', { expanded: false })[0]!)
  expect(open()).toBe(2)
  rerender(<ConversationView items={[...before]} source={{ ...source, numbering: 'first' }} />)
  expect(open()).toBe(2)
  rerender(<ConversationView items={after} source={{ ...source, numbering: 'second' }} />)
  expect(screen.queryAllByRole('button', { expanded: true })).toEqual([])
  expect(screen.getByText('Built.')).toBeInTheDocument()
})

it('fetches a picture in a result again under another numbering, and not under the same', async () => {
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
  const asked = vi.fn()
  server.use(
    http.get(
      `${DAEMON_URL}/v1/sessions/s1/items/1/media/0`,
      () => (asked(), new HttpResponse(new Uint8Array([1]), { headers: { 'content-type': 'image/png' } })),
    ),
  )
  const source = { daemonId: addDaemon().id, sessionId: 's1' }
  const items = (): ConversationItem[] => [{ ...tool(1, 'shot'), media: [{ kind: 'image', source: 'inline', index: 0 }] }]
  const { rerender } = render(<ConversationView items={items()} source={{ ...source, numbering: 'first' }} />, { wrapper: wrapper() })
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(1))
  rerender(<ConversationView items={items()} source={{ ...source, numbering: 'first' }} />)
  await screen.findByRole('img')
  expect(asked).toHaveBeenCalledTimes(1)
  rerender(<ConversationView items={items()} source={{ ...source, numbering: 'second' }} />)
  await waitFor(() => expect(asked).toHaveBeenCalledTimes(2))
  vi.unstubAllGlobals()
})
