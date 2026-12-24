import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { ConversationView } from './conversation-view'

const URL_OF = 'http://a.test/v1/sessions/s1/items/15/thinking'
const thought: ConversationItem = { seq: 15, kind: 'thinking', text: 'Look at the build first', status: 'done', thought: 'abc' }
const items: ConversationItem[] = [thought, { seq: 16, kind: 'reply', text: 'Fixed.' }]
let daemonId = ''

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  useDaemonsStore.getState().add({ name: 'a', url: 'http://a.test', token: 't' })
  daemonId = useDaemonsStore.getState().daemons[0]!.id
})
const show = () => render(<ConversationView items={items} source={{ daemonId, sessionId: 's1' }} />, { wrapper: wrapper() })
const line = () => screen.getByRole('button', { name: 'Thought · Look at the build first' })

it('shows one line of a thought, asks for all of it on a tap, and closes on another', async () => {
  const asked: string[] = []
  server.use(
    http.get(URL_OF, ({ request }) => {
      asked.push(new URL(request.url).search)
      return HttpResponse.json({ text: 'Look at the build first\n\nThe log names one file.', cut: true })
    }),
  )
  show()
  expect(line()).toHaveAttribute('aria-expanded', 'false')
  expect(asked).toEqual([])
  fireEvent.click(line())
  expect(await screen.findByText('The log names one file.')).toBeInTheDocument()
  expect(screen.getByText(/only its beginning is kept/)).toBeInTheDocument()
  fireEvent.click(line())
  expect(screen.queryByText('The log names one file.')).toBeNull()
  fireEvent.click(line())
  expect(screen.getByText('The log names one file.')).toBeInTheDocument()
  expect(asked).toEqual(['?thought=abc']) // kept: not asked for again
})

it('says when a thought is no longer kept, or why it cannot be read', async () => {
  server.use(http.get(URL_OF, () => HttpResponse.json({ detail: 'gone' }, { status: 404 })))
  const { unmount } = show()
  fireEvent.click(line())
  expect(await screen.findByText('This thought is no longer kept.')).toBeInTheDocument()
  unmount()
  server.use(http.get(URL_OF, () => HttpResponse.json({ detail: 'build-box cannot do this yet: update muxtower there' }, { status: 409 })))
  show()
  fireEvent.click(line())
  await waitFor(() => expect(screen.getByText(/update muxtower there/)).toBeInTheDocument())
})
