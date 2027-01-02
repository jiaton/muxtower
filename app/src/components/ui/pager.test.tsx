import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { keepFocus } from './gesture'
import { Pager } from './pager'

/** A horizontal wheel on the pager (a trackpad's swipe, or a mouse's back or forward made a gesture):
 *  whether the page took it (prevented the browser's own). */
function swipe(deltaX: number) {
  const event = new WheelEvent('wheel', { deltaX, deltaY: 0, bubbles: true, cancelable: true })
  screen.getByRole('region').dispatchEvent(event)
  return event.defaultPrevented
}

describe('Pager and the browser’s back and forward swipe', () => {
  it('takes a swipe toward a page it has; leaves one with no page that way to the browser', () => {
    render(
      <Pager label="Views" index={0} onIndexChange={vi.fn()}>
        <p>terminal</p>
        <p>conversation</p>
      </Pager>,
    )
    expect(swipe(-60)).toBe(false) // back, from the first page: the browser goes back in history
    expect(swipe(60)).toBe(true) // toward the conversation: the page turns
  })
  it('marks the page shown (data-current), and only that one', () => {
    const { rerender } = render(
      <Pager label="Views" index={0}>
        <p>terminal</p>
        <p>conversation</p>
      </Pager>,
    )
    const current = () => [...document.querySelectorAll('[data-current]')].map((el) => el.textContent)
    expect(current()).toEqual(['terminal'])
    rerender(
      <Pager label="Views" index={1}>
        <p>terminal</p>
        <p>conversation</p>
      </Pager>,
    )
    expect(current()).toEqual(['conversation'])
  })
  it('one page: every swipe is the browser’s', () => {
    render(
      <Pager label="Views" index={0}>
        <p>terminal</p>
      </Pager>,
    )
    expect(swipe(-60)).toBe(false)
    expect(swipe(60)).toBe(false)
  })
})

it('keepFocus keeps the focus for the primary button only, never a mouse’s back or forward', () => {
  const press = (button: number) => {
    const e = { button, preventDefault: vi.fn() }
    keepFocus(e)
    return e.preventDefault.mock.calls.length
  }
  expect(press(0)).toBe(1)
  expect(press(3)).toBe(0) // back
  expect(press(4)).toBe(0) // forward
})

describe('a finger on what the page takes away under it', () => {
  // As the browser has it: the touch goes on belonging to the element it began on, in the page or not.
  const at = (x: number, y = 100) => ({ touches: [{ clientX: x, clientY: y }] })
  const off = (x: number) => ({ touches: [], changedTouches: [{ clientX: x, clientY: 100 }] })

  function views() {
    const pull = { move: vi.fn(), end: vi.fn() }
    const { unmount } = render(
      <Pager label="Views" index={0} pastStart={pull}>
        <div data-testid="lines">
          <p>
            <span>first line</span>
          </p>
          <p>
            <span>second line</span>
          </p>
        </div>
      </Pager>,
    )
    const line = screen.getByText('first line')
    return { pull, line, unmount, moved: () => pull.move.mock.calls.map(([px]) => px as number) }
  }

  it('follows it on, from where it was, and hears no move twice', () => {
    const { pull, line, moved } = views()
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    fireEvent.touchMove(line, at(60))
    line.remove()
    fireEvent.touchMove(line, at(90))
    fireEvent.touchMove(line, at(130))
    expect(moved()).toEqual([0, 30, 60, 100])
    fireEvent.touchEnd(line, off(130))
    expect(pull.end).toHaveBeenCalledTimes(1)
    expect(pull.end).toHaveBeenCalledWith(100, expect.any(Number))
  })

  it('tells a swipe from a scroll, and holds the page still under a swipe, though it went before the first move', () => {
    const { line, moved } = views()
    fireEvent.touchStart(line, at(10))
    line.remove()
    expect(fireEvent.touchMove(line, at(40))).toBe(false)
    expect(fireEvent.touchMove(line, at(80, 160))).toBe(false)
    expect(moved()).toEqual([0, 40])
    fireEvent.touchEnd(line, off(80))

    const other = screen.getByText('second line')
    fireEvent.touchStart(other, at(10))
    other.remove()
    expect(fireEvent.touchMove(other, at(14, 160))).toBe(true) // a scroll: the browser's
    fireEvent.touchMove(other, at(90, 160))
    expect(moved()).toEqual([0, 40])
  })

  it('hears each move once where its line only moved to another place in the page', () => {
    const { pull, line, moved } = views()
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    screen.getByTestId('lines').append(line.parentElement!)
    fireEvent.touchMove(line, at(60))
    fireEvent.touchEnd(line, off(60))
    expect(moved()).toEqual([0, 30])
    expect(pull.end).toHaveBeenCalledTimes(1)
  })

  it('follows it on where its line is put in the page beside the pager', () => {
    const { pull, line, moved } = views()
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    document.body.append(line)
    fireEvent.touchMove(line, at(60))
    fireEvent.touchEnd(line, off(60))
    line.remove()
    expect(moved()).toEqual([0, 30])
    expect(pull.end).toHaveBeenCalledTimes(1)
  })

  it.each(['touchEnd', 'touchCancel'] as const)('hears nothing of it after %s', (how) => {
    const { pull, line, moved } = views()
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    line.remove()
    fireEvent[how](line, off(30))
    const [moves, ends] = [moved().length, pull.end.mock.calls.length]
    fireEvent.touchMove(line, at(90))
    fireEvent.touchEnd(line, off(90))
    expect(moved()).toHaveLength(moves)
    expect(pull.end).toHaveBeenCalledTimes(ends)
    expect(ends).toBe(1)
  })

  it('a second finger ends the swipe, and the first is heard no more', () => {
    const { pull, line, moved } = views()
    const other = screen.getByText('second line')
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    line.remove()
    fireEvent.touchStart(other, { touches: [...at(30).touches, ...at(200).touches] })
    fireEvent.touchMove(line, at(90))
    fireEvent.touchMove(other, at(90))
    expect(moved()).toEqual([0])
    fireEvent.touchStart(other, at(10)) // a new touch, the first one's line never told its end
    fireEvent.touchMove(line, at(90))
    expect(moved()).toEqual([0])
    fireEvent.touchMove(other, at(30))
    fireEvent.touchMove(other, at(50))
    expect(moved()).toEqual([0, 0, 20])
    expect(pull.end).not.toHaveBeenCalled()
  })

  it('leaves a swipe to what scrolls sideways around it, though the line in it went', () => {
    const { pull, line } = views()
    const block = screen.getByTestId('lines')
    block.style.overflowX = 'auto'
    for (const [name, value] of Object.entries({ scrollWidth: 900, clientWidth: 400 })) Object.defineProperty(block, name, { value })
    block.scrollLeft = 100
    fireEvent.touchStart(line, at(10))
    line.parentElement!.remove() // the whole row
    expect(fireEvent.touchMove(line, at(60))).toBe(true) // the block's own scroll
    fireEvent.touchMove(line, at(200))
    fireEvent.touchEnd(line, off(200))
    expect(pull.move).not.toHaveBeenCalled()

    block.scrollLeft = 0 // at its start: the swipe is the pager's
    const other = screen.getByText('second line')
    fireEvent.touchStart(other, at(10))
    other.remove()
    fireEvent.touchMove(other, at(60))
    expect(pull.move).toHaveBeenCalled()
  })

  it('hears a move once whose line goes while it is on its way', () => {
    const { line, moved } = views()
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    window.addEventListener('touchmove', () => line.remove(), { capture: true, once: true })
    fireEvent.touchMove(line, at(60))
    expect(moved()).toEqual([0, 30])
  })

  it('goes with the pager in the middle of a touch', () => {
    const { line, moved, unmount } = views()
    fireEvent.touchStart(line, at(10))
    fireEvent.touchMove(line, at(30))
    line.remove()
    unmount()
    fireEvent.touchMove(line, at(90))
    expect(moved()).toEqual([0])
  })

  it('leaves no listener on a line once the finger is off it', () => {
    const { line } = views()
    const [add, remove] = [vi.spyOn(line, 'addEventListener'), vi.spyOn(line, 'removeEventListener')]
    for (let i = 0; i < 3; i++) {
      fireEvent.touchStart(line, at(10))
      fireEvent.touchMove(line, at(30))
      fireEvent.touchEnd(line, off(30))
    }
    expect(add.mock.calls.length).toBeGreaterThan(0)
    expect(remove.mock.calls.map(([type, on]) => [type, on])).toEqual(add.mock.calls.map(([type, on]) => [type, on]))
  })
})
