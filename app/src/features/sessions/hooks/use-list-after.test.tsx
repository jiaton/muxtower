import { act, cleanup, render } from '@testing-library/react'
import { useRef, useSyncExternalStore } from 'react'
import { flushSync } from 'react-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { useListFollow } from '../follow-store'
import { useListAfter, type ListAt } from './use-list-after'

// The address comes with the choice here, so the router is always at rest. The gap between them: `-tab-groups.test.tsx`.
vi.mock('@tanstack/react-router', () => ({
  useRouterState: ({ select }: { select: (s: { status: string }) => boolean }) => select({ status: 'idle' }),
}))

const page = (id: string): ListAt => ({ search: { chip: id }, open: { daemonId: 'demo', sessionId: id } })

let address: ListAt
const heard = new Set<() => void>()
const shown: string[] = []

/** The address as the router tells it: urgent, whatever is being drawn. */
const go = (id: string) => {
  address = page(id)
  useListFollow.setState({ to: `demo/${id}` })
  heard.forEach((f) => f())
}

function List() {
  const at = useSyncExternalStore(
    (f) => (heard.add(f), () => heard.delete(f)),
    () => address,
  )
  const list = useListAfter(at, true, useRef(null))
  return (
    <p ref={(el) => void (el && shown.at(-1) !== el.textContent && shown.push(el.textContent))} key={list.search.chip}>
      {list.search.chip}
    </p>
  )
}

beforeEach(() => {
  vi.useFakeTimers()
  shown.length = 0
  address = page('a')
  render(<List />)
  act(() => go('b'))
  expect(shown).toEqual(['a'])
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  useListFollow.setState({ to: null, waits: false })
})

// What is begun in pieces inside `act` is drawn at its end: what is urgent meanwhile comes before it.
const WAIT_MS = 500
const LATEST_MS = 1000

test('another tab while the list of the one before is being drawn: that list never shows', () => {
  act(() => {
    vi.advanceTimersByTime(WAIT_MS) // b's list is begun
    flushSync(() => go('c'))
  })
  expect(shown).toEqual(['a'])
  expect(useListFollow.getState().waits).toBe(true)
  act(() => vi.advanceTimersByTime(LATEST_MS))
  expect(shown).toEqual(['a', 'c'])
  expect(useListFollow.getState().waits).toBe(false)
})

test('nor does it when it is not drawn before the other’s last moment, and the other’s comes then', () => {
  act(() => {
    vi.advanceTimersByTime(WAIT_MS)
    flushSync(() => go('c'))
    flushSync(() => vi.advanceTimersByTime(LATEST_MS))
    expect(shown).toEqual(['a', 'c'])
  })
  expect(shown).toEqual(['a', 'c'])
  act(() => vi.advanceTimersByTime(5 * LATEST_MS))
  expect(shown).toEqual(['a', 'c'])
  expect(useListFollow.getState().waits).toBe(false)
})

test('back to the first tab while the list of the second is being drawn: its own list stays', () => {
  act(() => {
    vi.advanceTimersByTime(WAIT_MS)
    flushSync(() => go('a'))
  })
  act(() => vi.advanceTimersByTime(5 * LATEST_MS))
  expect(shown).toEqual(['a'])
  expect(useListFollow.getState().waits).toBe(false)
})
