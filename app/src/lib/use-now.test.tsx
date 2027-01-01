import { act, render, screen } from '@testing-library/react'
import { Activity } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useNow } from './use-now'

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

const START = new Date('2026-11-02T15:00:00Z').getTime()
let draws = 0
function Clock() {
  draws++
  return <time>{Math.round((useNow(60_000) - START) / 1000)}</time>
}
const said = () => screen.getByRole('time').textContent

it('put away for longer than its step and shown again, it says the time at once', () => {
  vi.setSystemTime(START)
  const clock = (mode: 'visible' | 'hidden') => (
    <Activity mode={mode}>
      <Clock />
    </Activity>
  )
  const { rerender } = render(clock('visible'))
  act(() => rerender(clock('hidden')))
  act(() => void vi.advanceTimersByTime(600_000))
  act(() => rerender(clock('visible')))
  expect(said()).toBe('600')
  act(() => void vi.advanceTimersByTime(60_000))
  expect(said()).toBe('660')
})

it('it draws once as it comes: a list has one in many rows', () => {
  vi.setSystemTime(START)
  draws = 0
  render(<Clock />)
  expect(draws).toBe(1)
})
