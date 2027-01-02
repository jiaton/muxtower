import { expect, it } from 'vitest'
import { refusalWords } from './refusal'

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
