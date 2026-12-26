import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { UnsentNotice } from './unsent-notice'

const session = (fields: Partial<Session> = {}) => wholeSession({ id: 's1', name: 'Plan the launch', cwd: '/w', ...fields })
const MESSAGE = { id: 'u1', at: '2026-12-10T10:00:00Z' }
const UNSENT = { ...MESSAGE, linked_retry: false }
const LINKED = { ...MESSAGE, linked_retry: true }

function show(fields: Partial<Session>, status = 204, writable = true) {
  const asked = vi.fn()
  const answer = (what: string) => () => {
    asked(what)
    return status === 204
      ? new HttpResponse(null, { status })
      : HttpResponse.json({ detail: 'that message is no longer waiting in the input box' }, { status })
  }
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/unsent/u1/send`, answer('send')),
    http.delete(`${DAEMON_URL}/v1/sessions/s1/unsent/u1`, answer('dismiss')),
  )
  const { id } = addDaemon()
  render(<UnsentNotice daemonId={id} session={session(fields)} writable={writable} />, { wrapper: wrapper() })
  return asked
}

it('says a message is typed but not sent, and Send presses Enter for it on the daemon', async () => {
  const asked = show({ unsent: UNSENT })
  expect(screen.getByText(/Typed but not sent: your message is still in the agent’s input box\./)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  await waitFor(() => expect(asked).toHaveBeenCalledWith('send'))
})

it('leaves it in the box when dismissed, and says why Send did nothing', async () => {
  const asked = show({ unsent: UNSENT }, 409)
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
  expect(await screen.findByText('that message is no longer waiting in the input box')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Leave it in the input box' }))
  await waitFor(() => expect(asked).toHaveBeenCalledWith('dismiss'))
})

it('shows nothing when every message went, and no Send where nothing can be typed', () => {
  show({})
  expect(screen.queryByText(/Typed but not sent/)).toBeNull()
  show({ unsent: UNSENT }, 204, false)
  expect(screen.getByText(/Typed but not sent/)).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Send' })).toBeNull()
})

it.each([LINKED, MESSAGE, { ...MESSAGE, linked_retry: null }])('warns before a possible duplicate for %o', async (unsent) => {
  const asked = show({ unsent })
  expect(screen.getByText('This message may already have been sent. Check the conversation before retrying.')).toBeTruthy()
  expect(screen.queryByText(/input box/)).toBeNull()
  expect(asked).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await waitFor(() => expect(asked.mock.calls).toEqual([['send']]))
})

it('lets the owner dismiss a linked retry without sending, even when read-only', async () => {
  const asked = show({ unsent: LINKED }, 204, false)
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  await waitFor(() => expect(asked.mock.calls).toEqual([['dismiss']]))
})

it('disables both actions offline', () => {
  show({ unsent: LINKED, offline: true })
  for (const name of ['Dismiss', 'Retry']) expect(screen.getByRole('button', { name })).toHaveProperty('disabled', true)
})

it('does not describe a stale linked retry as waiting in the input box', async () => {
  show({ unsent: LINKED }, 404)
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('This message is no longer available to retry.')).toBeTruthy()
  expect(screen.queryByText(/input box/)).toBeNull()
})

it('shows the reason for a refusal only on the affected retry and dismisses the next by its own id', async () => {
  const dismissed = vi.fn()
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/unsent/u1/send`, () =>
      HttpResponse.json({ detail: 'the link to its agent is down' }, { status: 409 }),
    ),
    http.delete(`${DAEMON_URL}/v1/sessions/s1/unsent/u2`, () => {
      dismissed()
      return new HttpResponse(null, { status: 204 })
    }),
  )
  const { id } = addDaemon()
  const notice = (key: string) => <UnsentNotice daemonId={id} session={session({ unsent: { ...LINKED, id: key } })} />
  const { rerender } = render(notice('u1'), { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('the link to its agent is down')).toBeTruthy()
  rerender(notice('u2'))
  expect(screen.queryByText('the link to its agent is down')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  await waitFor(() => expect(dismissed).toHaveBeenCalledOnce())
})
