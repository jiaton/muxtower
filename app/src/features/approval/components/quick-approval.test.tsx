import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { useState } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { addDaemon, wrapper } from '@/test/render'
import { drawRowRequests, routed } from '@/test/row-requests'
import { DAEMON_URL, server } from '@/test/server'
import { promptIdOf } from '../model/prompt-id'
import { QuickApproval } from './quick-approval'
import { RowAnswer } from './row-answer'

// What a list's row offers for the request its session waits on: approve only where all of it can be read there.

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const LABEL = "Yes, and don't ask again for make commands in /srv/made-up/shop-api"
const bash: PendingAction = {
  state: 'needs_permission',
  tool_name: 'Bash',
  detail: 'make build\n\nmake   test',
  request_id: 'r1',
  recommended: '1',
  questions: [],
  options: [
    { key: '1', label: LABEL },
    { key: '2', label: 'No' },
  ],
}

async function show(first: PendingAction, { path = '/', replace = false } = {}) {
  const asked: string[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/:way`, ({ params }) => {
      asked.push(String(params.way))
      return HttpResponse.json({ session_id: 's1', state: 'busy' })
    }),
    http.get(`${DAEMON_URL}/v1/sessions`, () => HttpResponse.json([])),
  )
  const { id } = addDaemon()
  let becomes: (pending: PendingAction) => void = () => undefined
  function Row() {
    const [pending, set] = useState(first)
    becomes = set
    const what = { daemonId: id, sessionId: 's1', pending }
    return replace ? <RowAnswer {...what} replace /> : <QuickApproval {...what} />
  }
  const { router, page } = routed(Row, path.replace('ID', id))
  const Wrapper = wrapper()
  const { container } = render(<Wrapper>{page}</Wrapper>)
  await screen.findByRole('button', { name: 'Deny' })
  return { asked, router, container, id, becomes: (pending: PendingAction) => act(() => becomes(pending)) }
}
const approve = () => screen.queryByRole('button', { name: LABEL })
const review = () => screen.queryByRole('button', { name: 'Open to review' })
const text = (container: HTMLElement) => container.querySelector('[data-row-request]')?.textContent ?? null

it.each([1, 4])('%i lines stand there as they came, and are approved there', async (lines) => {
  drawRowRequests(() => lines)
  const { asked, container } = await show(bash)
  expect(text(container)).toBe(bash.detail)
  expect(review()).toBeNull()
  fireEvent.click(approve()!)
  await waitFor(() => expect(asked).toEqual(['approve']))
})

it.each([
  ['5 lines', 5],
  ['not laid out yet', 0],
])('%s: not approved there; it can be declined', async (_, lines) => {
  drawRowRequests(() => lines)
  const { asked } = await show(bash)
  expect(approve()).toBeNull()
  expect(review()).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Deny' }))
  await waitFor(() => expect(asked).toEqual(['deny']))
})

it('only the notice that it waits: no text, and no approve', async () => {
  drawRowRequests()
  const { container } = await show({ ...bash, tool_name: null, detail: 'Claude needs your permission', detail_is_notice: true })
  expect(text(container)).toBeNull()
  expect([approve(), review()]).toEqual([null, expect.anything()])
})

it('another text is measured anew, and so is the same one when its width changes', async () => {
  let lines = 1
  const told: (() => void)[] = []
  vi.stubGlobal(
    'ResizeObserver',
    class {
      tell: () => void
      constructor(tell: () => void) {
        this.tell = tell
      }
      observe(el: Element) {
        if (el.hasAttribute('data-row-request')) told.push(this.tell)
      }
      disconnect() {}
    },
  )
  drawRowRequests(() => lines)
  const { becomes } = await show(bash)
  expect(approve()).not.toBeNull()
  lines = 5
  becomes({ ...bash, detail: 'make release', request_id: 'r2' })
  expect(approve()).toBeNull()
  lines = 4 // unfolded: wider
  act(() => told.at(-1)!())
  expect(approve()).not.toBeNull()
  lines = 5
  act(() => told.at(-1)!())
  expect(approve()).toBeNull()
})

it('another text that is not laid out does not count as fitting because the last one did', async () => {
  let lines = 1
  drawRowRequests(() => lines)
  const { becomes } = await show(bash)
  expect(approve()).not.toBeNull()
  lines = 0 // the drawer is shut
  becomes({ ...bash, detail: 'make release', request_id: 'r2' })
  expect([approve(), review()]).toEqual([null, expect.anything()])
})

it('opens its session with this request, told in the history and not in the address, and answers nothing', async () => {
  drawRowRequests(() => 9)
  const { asked, router, id } = await show(bash)
  const before = router.history.length
  fireEvent.click(review()!)
  await waitFor(() => expect(router.state.location.pathname).toBe(`/d/${id}/s/s1`))
  expect(router.state.location.state.review).toEqual({ prompt: promptIdOf(bash), at: expect.any(Number) })
  expect(router.state.location.href).toBe(`/d/${id}/s/s1`)
  expect(router.history.length).toBe(before + 1)
  expect(asked).toEqual([])
})

it.each([
  ['where it is open already', { path: '/d/ID/s/s1' }],
  ["from the page's drawer", { replace: true }],
])('%s: no entry more in the history, and each tap is another one', async (_, how) => {
  drawRowRequests(() => 9)
  const { router } = await show(bash, how)
  const before = router.history.length
  const now = vi.spyOn(Date, 'now').mockReturnValue(1)
  fireEvent.click(review()!)
  await waitFor(() => expect(router.state.location.state.review?.at).toBe(1))
  expect(router.history.length).toBe(before)
  now.mockReturnValue(2)
  if ('path' in how) {
    fireEvent.click(review()!)
    await waitFor(() => expect(router.state.location.state.review?.at).toBe(2))
  }
})

it('the text opens the session too, out of the way of the keyboard; a daemon that takes no Deny offers none', async () => {
  drawRowRequests()
  const { container, becomes, id } = await show(bash)
  const link = container.querySelector('a[data-row-request]')!
  expect(link).toHaveAttribute('tabindex', '-1')
  expect(link).toHaveAttribute('href', `/d/${id}/s/s1`)
  becomes({ ...bash, can_deny: false })
  expect(screen.queryByRole('button', { name: 'Deny' })).toBeNull()
})
