import { act, renderHook, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useRefusals } from '../model/refusal'
import { useAnswer, useApprove, useDeny } from './use-approval'

// What is drawn may change in the very moment of a tap (a list's row stays from one request to the next): the answer is
// for the request that was tapped, and so is what is said of it.

const first = { request_id: 'r1', tool_name: 'Bash', detail: 'make build' }
const second = { request_id: 'r2', tool_name: 'Bash', detail: 'make test' }

beforeEach(() => useRefusals.setState({ of: {} }))

it.each([
  ['approve', 'approve'],
  ['form', 'approve'],
  ['deny', 'deny'],
] as const)('%s: names the request tapped, drawn anew before it went', async (kind, path) => {
  const daemon = addDaemon()
  const named: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s/${path}`, async ({ request }) => {
      named.push(((await request.json()) as { expected?: unknown }).expected)
      return HttpResponse.json({ detail: 'not the one', code: 'request_changed' }, { status: 409 })
    }),
  )
  const hook = renderHook(
    ({ prompt }) => ({
      approve: useApprove(daemon.id, 's', prompt),
      form: useAnswer(daemon.id, 's', prompt),
      deny: useDeny(daemon.id, 's', prompt),
    }),
    { initialProps: { prompt: first }, wrapper: wrapper() },
  )
  const { approve, form, deny } = hook.result.current
  act(() => {
    if (kind === 'approve') approve.mutate('1')
    else if (kind === 'form') form.mutate({ answers: [['SQLite']] })
    else deny.mutate()
    hook.rerender({ prompt: second })
  })
  await waitFor(() => expect(named).toHaveLength(1))
  expect(named).toEqual(['r1'])
  await waitFor(() => expect(useRefusals.getState().of[`${daemon.id}/s`]).toEqual({ asked: first, answer: kind }))
})
