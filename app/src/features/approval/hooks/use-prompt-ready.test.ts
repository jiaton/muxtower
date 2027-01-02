import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Asked } from '../model/prompt-id'
import { PROMPT_ARM_MS } from '@/lib/shortcuts'
import { usePromptReady } from './use-prompt-ready'

const first: Asked = { request_id: 'r1', tool_name: 'Bash', detail: 'make build' }
const second: Asked = { request_id: 'r2', tool_name: 'Bash', detail: 'make build' } // the same words, another request

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

const shown = (prompt: Asked | null, session = 's1') => {
  const seen: boolean[] = []
  const hook = renderHook(({ prompt, session }: { prompt: Asked | null; session: string }) => seen.push(usePromptReady(session, prompt)), {
    initialProps: { prompt, session },
  })
  const show = (next: Asked | null, on = session) => {
    seen.length = 0
    hook.rerender({ prompt: next, session: on })
    return seen.at(-1)
  }
  return { show, seen, now: () => seen.at(-1) }
}

it('one that takes the place of another is not ready at first', () => {
  const { show, now } = shown(first)
  expect(now()).toBe(true)
  expect(show(second)).toBe(false)
  act(() => void vi.advanceTimersByTime(PROMPT_ARM_MS - 1))
  expect(now()).toBe(false)
  act(() => void vi.advanceTimersByTime(1))
  expect(now()).toBe(true)
  expect(show({ ...first })).toBe(false) // and the next, once more
})

it('is ready at once where none was, in another session, and when the same one is told again', () => {
  const { show } = shown(null)
  expect(show(first)).toBe(true)
  expect(show({ ...first, kind: 'tool' })).toBe(true)
  expect(show(null)).toBe(true)
  expect(show(second)).toBe(true)
  expect(show(first, 's2')).toBe(true)
})

it('an id that comes a moment later makes no other of it, and the next is told by it', () => {
  const { show } = shown({ tool_name: 'Bash', detail: 'make build' })
  expect(show(first)).toBe(true)
  expect(show(second)).toBe(false)
})
