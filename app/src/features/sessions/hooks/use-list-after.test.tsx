import { act, cleanup, render, screen } from '@testing-library/react'
import { useLayoutEffect, useRef, useSyncExternalStore } from 'react'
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

const CHIPS = ['a', 'b', 'c', 'd']
/** The chips' row, as the page has it: how far it is scrolled, and how far it goes when a chip is newly chosen. */
const row = { left: 0, jump: 0 }
const pressed = vi.fn()

function List() {
  const at = useSyncExternalStore(
    (f) => (heard.add(f), () => heard.delete(f)),
    () => address,
  )
  const pane = useRef<HTMLDivElement>(null)
  const list = useListAfter(at, true, pane)
  return (
    <div ref={pane} onPointerDown={pressed} onClick={pressed}>
      <Chips chosen={list.search.chip} />
      <p ref={(el) => void (el && shown.at(-1) !== el.textContent && shown.push(el.textContent))} key={list.search.chip}>
        {list.search.chip}
      </p>
    </div>
  )
}

function Chips({ chosen }: { chosen: string | undefined }) {
  const was = useRef(chosen)
  useLayoutEffect(() => {
    if (was.current !== chosen) row.left += row.jump
    was.current = chosen
  }, [chosen])
  return (
    <nav>
      {CHIPS.map((id) => (
        <span key={id} data-chip-id={id}>
          <a data-current={id === chosen}>chip {id}</a>
        </span>
      ))}
    </nav>
  )
}

beforeEach(() => {
  vi.useFakeTimers()
  shown.length = 0
  Object.assign(row, { left: 0, jump: 0 })
  pressed.mockClear()
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    return new DOMRect(CHIPS.indexOf(this.getAttribute('data-chip-id') ?? '') * 80 - row.left, 0, 72, 32)
  })
  address = page('a')
  render(<List />)
  act(() => go('b'))
  expect(shown).toEqual(['a'])
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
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

// A press in the gap: the new list is there, and not painted yet.
const scrolled = () => screen.getByRole('navigation').dispatchEvent(new Event('scroll'))
const comes = () => {
  act(() => vi.advanceTimersByTime(WAIT_MS))
  expect(shown).toEqual(['a', 'b'])
}
const painted = () => act(() => vi.advanceTimersByTime(50))
const press = (type: 'pointerdown' | 'click', on: HTMLElement) =>
  void on.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, pointerId: 1, pointerType: 'touch' }))
const chip = (id: string) => screen.getByText(`chip ${id}`)
/** What the page heard of a finger's press on it. */
const heardOf = (on: HTMLElement) => {
  pressed.mockClear()
  press('pointerdown', on)
  press('click', on)
  return pressed.mock.calls.map(([e]) => (e as Event).type)
}

test('a chip that is what it was: its press counts, and its click alone, where the finger was never told of', () => {
  comes()
  press('click', chip('c'))
  expect(pressed).toHaveBeenCalledTimes(1)
  expect(heardOf(chip('d'))).toEqual(['pointerdown', 'click'])
})

test('a finger that went down on such a chip before the change and lifts after it: its click counts', () => {
  painted()
  press('pointerdown', chip('c'))
  comes()
  press('click', chip('c'))
  expect(pressed.mock.calls.map(([e]) => (e as Event).type)).toEqual(['pointerdown', 'click'])
})

test('a chip that the change moved: nothing, also when the page is told of the scrolling before the press', () => {
  row.jump = 40
  comes()
  expect(heardOf(chip('c'))).toEqual([])
  scrolled()
  expect(heardOf(chip('c'))).toEqual([])
  painted()
  expect(heardOf(chip('c'))).toEqual(['pointerdown', 'click'])
})

test('the row scrolled by hand while the list is waited for: where its chips stand then is what counts', () => {
  painted()
  row.left = 40
  scrolled()
  comes()
  expect(heardOf(chip('c'))).toEqual(['pointerdown', 'click'])
})

test('the chip just chosen, the one just let go, and a row: nothing, though none of them moved', () => {
  comes()
  expect(heardOf(chip('b'))).toEqual([])
  expect(heardOf(chip('a'))).toEqual([])
  expect(heardOf(screen.getByText('b'))).toEqual([])
  painted()
  expect(heardOf(chip('b'))).toEqual(['pointerdown', 'click'])
})

test('a list that came before its chips could be looked at: nothing, as no one knows where they stood', () => {
  act(() => flushSync(() => go('c')))
  const frame = vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(0) // the frame never comes
  act(() => flushSync(() => go('a')))
  act(() => flushSync(() => go('b')))
  comes()
  expect(heardOf(chip('d'))).toEqual([])
  frame.mockRestore()
})
