import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SETTLE_MAX_MS, useSettling } from './use-settling'

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())
const start = (known: boolean) => renderHook(({ known }) => useSettling(known), { initialProps: { known } })

it('settles until all is known, and never again: a failed query asked anew, a later answer', () => {
  const { result, rerender } = start(false)
  expect(result.current).toBe(true)
  rerender({ known: true })
  expect(result.current).toBe(false)
  rerender({ known: false })
  expect(result.current).toBe(false)
})

it('is over after a while when an answer never comes, and stays so when it comes after all', () => {
  const { result, rerender } = start(false)
  act(() => void vi.advanceTimersByTime(SETTLE_MAX_MS - 1))
  expect(result.current).toBe(true)
  act(() => void vi.advanceTimersByTime(1))
  expect(result.current).toBe(false)
  rerender({ known: true })
  rerender({ known: false })
  expect(result.current).toBe(false)
})

it('does not settle at all where everything is known from the start', () => {
  const { result, rerender } = start(true)
  expect(result.current).toBe(false)
  rerender({ known: false })
  expect(result.current).toBe(false)
})
