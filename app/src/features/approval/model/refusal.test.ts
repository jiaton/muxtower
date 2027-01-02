import { expect, it, vi } from 'vitest'
import { ApiError, isRequestChanged } from '@/lib/api/client'
import type { ConflictResponse } from '@/lib/api/types'
import { refusalWords, useRefusals } from './refusal'

const first = { request_id: 'r1', tool_name: 'Bash', detail: 'make build' }
const second = { request_id: 'r2', tool_name: 'Bash', detail: 'make test' }

it('says that the request changed, what was not done, and that the new one is here', () => {
  expect(refusalWords({ asked: first, answer: 'approve' }, second)).toBe('The request changed. Nothing was approved. This is the new one.')
  expect(refusalWords({ asked: first, answer: 'deny' }, second)).toBe('The request changed. Nothing was declined. This is the new one.')
  expect(refusalWords({ asked: first, answer: 'form' }, second)).toBe('The request changed. Nothing was sent. This is the new one.')
})

it('says it was answered where nothing waits any more', () => {
  for (const answer of ['approve', 'deny', 'form'] as const)
    expect(refusalWords({ asked: first, answer }, null)).toBe('Already answered. Nothing was sent.')
})

it('calls nothing new while the list still shows the old one', () => {
  expect(refusalWords({ asked: first, answer: 'approve' }, first)).toBe('The request changed. Nothing was approved.')
})

it('is told for a while, and a later one for its own while', () => {
  vi.useFakeTimers()
  const { tell } = useRefusals.getState()
  const told = () => useRefusals.getState().of.a
  tell('a', { asked: first, answer: 'approve' })
  vi.advanceTimersByTime(6000)
  tell('a', { asked: second, answer: 'deny' })
  vi.advanceTimersByTime(6000)
  expect(told()).toEqual({ asked: second, answer: 'deny' })
  vi.advanceTimersByTime(4000)
  expect(told()).toBeUndefined()
  vi.useRealTimers()
})

it('knows a refusal by its code, and in the words of a daemon from before it', () => {
  const refused = (status: number, said: ConflictResponse) => isRequestChanged(new ApiError(status, said.detail, true, said))
  expect(refused(409, { detail: 'not the one waiting', code: 'request_changed' })).toBe(true)
  expect(refused(409, { detail: 'already answered where it runs' })).toBe(true)
  expect(refused(409, { detail: 'the dialog is not on screen yet' })).toBe(false)
  expect(refused(500, { detail: 'already answered where it runs' })).toBe(false)
})
