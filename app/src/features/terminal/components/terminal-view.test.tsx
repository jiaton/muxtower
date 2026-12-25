import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { paneDrag, useLayoutPrefs } from '@/lib/layout-prefs'
import { TerminalView } from './terminal-view'

const LINE_PX = 20
let boxHeight = 600
let boxWidth = 800
let resized: (() => void) | null = null

beforeEach(() => {
  vi.useFakeTimers()
  boxHeight = 600
  boxWidth = 800
  vi.spyOn(console, 'info').mockImplementation(() => {})
  // jsdom lays nothing out: lines are LINE_PX tall, the box is `boxHeight`.
  Object.defineProperty(HTMLElement.prototype, 'offsetHeight', { configurable: true, get: () => LINE_PX })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => boxHeight })
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => boxWidth })
  Object.defineProperty(HTMLElement.prototype, 'scrollHeight', {
    configurable: true,
    get(this: HTMLElement) {
      return (this.querySelector('[role=log] > div:last-child')?.children.length ?? 0) * LINE_PX
    },
  })
  HTMLElement.prototype.getBoundingClientRect = () => ({ width: 80, height: LINE_PX }) as DOMRect
  globalThis.ResizeObserver = class {
    constructor(callback: () => void) {
      resized = callback
    }
    observe() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

const output = (from: number, to: number) => Array.from({ length: to - from }, (_, i) => `line ${from + i}`).join('\n')
const shownLines = () => [...screen.getByRole('log').lastElementChild!.children].map((d) => d.textContent)

it('keeps the reader where they are while output pushes lines off the top, and trims them back at the bottom', () => {
  const { rerender } = render(<TerminalView ansi={output(0, 50)} fontSize={13} />)
  const log = screen.getByRole('log')
  log.scrollTop = 100 // scrolled up, reading
  fireEvent.scroll(log)
  let writes = 0
  const real = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop')!
  Object.defineProperty(log, 'scrollTop', {
    configurable: true,
    get: () => real.get!.call(log),
    set: (v: number) => {
      writes++
      real.set!.call(log, v)
    },
  })
  rerender(<TerminalView ansi={output(5, 55)} fontSize={13} />) // five lines pushed off the top
  expect(writes).toBe(0) // nothing moved under the reader, no scroll written mid-gesture
  expect(shownLines()[0]).toBe('line 0') // still there, above
  expect(shownLines().at(-1)).toBe('line 54')

  log.scrollTop = log.scrollHeight // back at the bottom
  fireEvent.scroll(log)
  rerender(<TerminalView ansi={output(6, 56)} fontSize={13} />)
  expect(shownLines()[0]).toBe('line 6')
  expect(shownLines()).toHaveLength(50)
})

it('a bar under it from the start: the pane is fitted as if it were gone, and not again as it goes or comes back', () => {
  const onFit = vi.fn()
  const bar = document.createElement('section') // 1 line tall here (`offsetHeight`), so its height is set
  let barHeight = 14 * LINE_PX
  Object.defineProperty(bar, 'offsetHeight', { get: () => barHeight })
  boxHeight = 600 - barHeight
  render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} under={{ current: bar }} />)
  act(() => vi.advanceTimersByTime(300))
  expect(onFit.mock.calls.map(([s]) => s.rows)).toEqual([600 / LINE_PX])
  for (const height of [0, 14 * LINE_PX]) {
    barHeight = height
    boxHeight = 600 - height
    act(() => {
      resized!()
      vi.advanceTimersByTime(300)
    })
  }
  expect(onFit).toHaveBeenCalledTimes(1)
})

it('never resizes the pane for what comes and goes around the view; a window resized once', () => {
  const onFit = vi.fn()
  render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
  act(() => vi.advanceTimersByTime(300))
  expect(onFit).toHaveBeenCalledTimes(1)
  const rows = onFit.mock.calls[0]![0].rows
  for (const shrink of [3, 6, 12]) {
    boxHeight -= shrink * LINE_PX // Live's row, a quote card, the + panel, a long draft
    act(() => {
      resized!()
      vi.advanceTimersByTime(300)
    })
  }
  boxHeight += 21 * LINE_PX // all gone again
  act(() => {
    resized!()
    vi.advanceTimersByTime(300)
  })
  expect(onFit).toHaveBeenCalledTimes(1) // nothing sent: no repaint
  const tall = window.innerHeight
  Object.defineProperty(window, 'innerHeight', { value: tall - 10 * LINE_PX, configurable: true })
  boxHeight -= 10 * LINE_PX // the window made shorter
  act(() => {
    resized!()
    vi.advanceTimersByTime(300)
  })
  expect(onFit).toHaveBeenCalledTimes(2)
  expect(onFit.mock.calls[1]![0].rows).toBe(rows - 10)
  Object.defineProperty(window, 'innerHeight', { value: tall, configurable: true })
})

it('marks a screen as last seen as updating, until the live one comes, with no other change', () => {
  const { rerender } = render(<TerminalView ansi={'$ ls\nREADME.md'} fontSize={13} stale />)
  expect(screen.getByText('Updating…')).toBeTruthy()
  expect(screen.getByText('README.md')).toBeTruthy() // the kept screen shows meanwhile
  rerender(<TerminalView ansi={'$ ls\nREADME.md\nsrc'} fontSize={13} />)
  expect(screen.queryByText('Updating…')).toBeNull()
  expect(screen.getByText('src')).toBeTruthy()
})

describe('a deliberate frame change always refits, even back to the size before', () => {
  const setWindow = (w: number, h: number) => {
    Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: h, configurable: true })
  }
  const settle = (change: () => void) =>
    act(() => {
      change()
      vi.advanceTimersByTime(300)
    })
  const sizes = (onFit: ReturnType<typeof vi.fn>) => onFit.mock.calls.map(([s]) => `${s.cols}x${s.rows}`)
  let win: [number, number]
  beforeEach(() => {
    win = [window.innerWidth, window.innerHeight]
    setWindow(1440, 900)
  })
  afterEach(() => {
    setWindow(...win)
    useLayoutPrefs.setState({ layout: 'full', previous: 'full' })
  })

  it('holds fits through pauses in a pane drag and sends only its settled size', () => {
    const onFit = vi.fn()
    render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
    settle(() => paneDrag.setState(true))
    for (const width of [900, 950, 1000]) {
      boxWidth = width
      settle(() => resized!())
    }
    expect(onFit).not.toHaveBeenCalled()
    settle(() => paneDrag.setState(false))
    expect(sizes(onFit)).toEqual(['124x30'])
  })

  it('full screen in, then out within 10 s: fitted to the bigger size, then back', () => {
    const onFit = vi.fn()
    render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
    act(() => vi.advanceTimersByTime(300))
    settle(() => {
      setWindow(1440, 1000)
      ;[boxWidth, boxHeight] = [1000, 700]
      document.dispatchEvent(new Event('fullscreenchange'))
      resized!()
    })
    settle(() => {
      setWindow(1440, 900)
      ;[boxWidth, boxHeight] = [800, 600]
      document.dispatchEvent(new Event('fullscreenchange'))
      resized!()
    })
    expect(sizes(onFit)).toEqual(['99x30', '124x35', '99x30'])
    expect(console.info).toHaveBeenLastCalledWith('[terminal]', 'fitted to 99x30 (frame: fullscreen)')
  })

  it('full screen on a touch screen (only the height changes) fits the taller and the shorter view', () => {
    const matchMedia = window.matchMedia
    window.matchMedia = ((q: string) => ({
      matches: q === '(pointer: coarse)',
      addEventListener() {},
      removeEventListener() {},
    })) as unknown as typeof window.matchMedia
    try {
      const onFit = vi.fn()
      render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
      act(() => vi.advanceTimersByTime(300))
      settle(() => {
        boxHeight = 700
        document.dispatchEvent(new Event('fullscreenchange'))
        resized!()
      })
      settle(() => {
        boxHeight = 600
        document.dispatchEvent(new Event('fullscreenchange'))
        resized!()
      })
      expect(sizes(onFit)).toEqual(['99x30', '99x35', '99x30'])
    } finally {
      window.matchMedia = matchMedia
    }
  })

  it('a layout switch, and back within 10 s, fits both ways', () => {
    const onFit = vi.fn()
    render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
    act(() => vi.advanceTimersByTime(300))
    settle(() => {
      useLayoutPrefs.getState().setLayout('session')
      boxWidth = 1200
      resized!()
    })
    settle(() => {
      useLayoutPrefs.getState().setLayout('full')
      boxWidth = 800
      resized!()
    })
    expect(sizes(onFit)).toEqual(['99x30', '149x30', '99x30'])
    expect(console.info).toHaveBeenLastCalledWith('[terminal]', 'fitted to 99x30 (frame: layout)')
  })

  it('a window resized A, B, A within 10 s fits both times', () => {
    const onFit = vi.fn()
    render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
    act(() => vi.advanceTimersByTime(300))
    settle(() => {
      setWindow(1000, 900)
      boxWidth = 500
      window.dispatchEvent(new Event('resize'))
      resized!()
    })
    settle(() => {
      setWindow(1440, 900)
      boxWidth = 800
      window.dispatchEvent(new Event('resize'))
      resized!()
    })
    expect(sizes(onFit)).toEqual(['99x30', '62x30', '99x30'])
  })

  it('a scrollbar coming and going (content only) is still not bounced back to', () => {
    const onFit = vi.fn()
    render(<TerminalView ansi={output(0, 50)} fontSize={13} onFit={onFit} />)
    act(() => vi.advanceTimersByTime(300))
    settle(() => {
      boxWidth = 785 // a scrollbar came
      resized!()
    })
    settle(() => {
      boxWidth = 800 // and went
      resized!()
    })
    expect(sizes(onFit)).toEqual(['99x30', '98x30'])
    expect(console.info).toHaveBeenLastCalledWith('[terminal]', 'fitted to 98x30 (content)')
  })
})

describe('Fit width, offered by a view that fits', () => {
  let linesWidth = 0
  beforeEach(() => {
    linesWidth = 800
    Object.defineProperty(HTMLElement.prototype, 'scrollWidth', { configurable: true, get: () => Math.max(boxWidth, linesWidth) })
  })
  afterEach(() => void Reflect.deleteProperty(HTMLElement.prototype, 'scrollWidth'))

  const offer = () => screen.queryByRole('button', { name: 'Fit width' })
  const pass = (ms: number) => act(() => void vi.advanceTimersByTime(ms))
  const view = (onFit: () => void, to = 50, fitting = false) => (
    <TerminalView ansi={output(0, to)} fontSize={13} onFit={onFit} onFitRequest={() => {}} fitting={fitting} />
  )

  it('comes when another view makes the pane wider; a tap sends this view’s size again, and nothing else does', () => {
    const onFit = vi.fn()
    const { rerender } = render(view(onFit))
    pass(5000)
    expect(offer()).toBeNull() // the lines fit
    linesWidth = 1300
    rerender(view(onFit, 51))
    expect(offer()).not.toBeNull()
    pass(20_000)
    expect(onFit).toHaveBeenCalledTimes(1) // never by itself: two views would fight over the pane
    fireEvent.click(offer()!)
    expect(offer()).toBeNull()
    pass(300)
    expect(onFit).toHaveBeenCalledTimes(2)
    expect(onFit.mock.calls[1]).toEqual(onFit.mock.calls[0])
    linesWidth = 800
    rerender(view(onFit, 52))
    pass(5000)
    expect(offer()).toBeNull()
  })

  it('not while the view is resized or rotated and the agent draws again, however long the fit takes to arrive', () => {
    const onFit = vi.fn()
    const { rerender } = render(view(onFit))
    pass(5000)
    boxWidth = 400 // rotated: the lines are still the wide pane's
    act(() => resized!())
    rerender(view(onFit, 51))
    expect(offer()).toBeNull()
    pass(300)
    expect(onFit).toHaveBeenCalledTimes(2)
    rerender(view(onFit, 51, true))
    pass(6000) // a slow link
    expect(offer()).toBeNull()
    rerender(view(onFit, 51))
    pass(400)
    expect(offer()).toBeNull() // arrived, not drawn yet
    linesWidth = 400
    rerender(view(onFit, 52))
    pass(5000)
    expect(offer()).toBeNull()
  })

  it('comes when the fit failed: the lines stay too wide', () => {
    linesWidth = 1300
    const onFit = vi.fn()
    const { rerender } = render(view(onFit, 50, true))
    pass(5000)
    expect(offer()).toBeNull()
    rerender(view(onFit))
    pass(1600)
    expect(offer()).not.toBeNull()
  })

  it('goes when the view itself becomes wide enough, with nothing drawn again', () => {
    linesWidth = 1300
    render(view(() => {}))
    pass(2000)
    expect(offer()).not.toBeNull()
    boxWidth = 1300
    act(() => resized!())
    pass(5000)
    expect(offer()).toBeNull()
  })

  describe('scrolled up, with lines pushed off the top kept', () => {
    const wideLine = (n: number) => `wide ${n}`
    const text = (from: number, to: number, line: (n: number) => string) =>
      Array.from({ length: to - from }, (_, i) => line(from + i)).join('\n')
    const draw = (ansi: string, onFit: () => void) => <TerminalView ansi={ansi} fontSize={13} onFit={onFit} onFitRequest={() => {}} />
    beforeEach(() => {
      // As wide as its widest line: the wide pane's are 1300, the others fit.
      Object.defineProperty(HTMLElement.prototype, 'scrollWidth', {
        configurable: true,
        get(this: HTMLElement) {
          return this.textContent?.includes('wide') ? 1300 : boxWidth
        },
      })
    })
    /** Fitted, the pane then made wide, the reader scrolled up as five lines go off the top. */
    const readingWide = (onFit: () => void) => {
      const { rerender } = render(draw(output(0, 50), onFit))
      pass(5000)
      rerender(draw(text(0, 50, wideLine), onFit))
      const log = screen.getByRole('log')
      log.scrollTop = 200
      fireEvent.scroll(log)
      rerender(draw(text(5, 55, wideLine), onFit))
      expect(shownLines()).toHaveLength(55)
      return { rerender, log }
    }

    it('a tap takes them away, with the reader’s place, and the offer stays away', () => {
      const onFit = vi.fn()
      const { rerender, log } = readingWide(onFit)
      fireEvent.click(offer()!)
      pass(300)
      expect(onFit).toHaveBeenCalledTimes(2)
      expect(shownLines()[0]).toBe('wide 5')
      expect(log.scrollTop).toBe(200 - 5 * LINE_PX)
      rerender(draw(text(8, 58, wideLine), onFit)) // more of the wide pane's, before the pane has its size: not kept
      expect(shownLines()[0]).toBe('wide 8')
      rerender(draw(output(0, 50), onFit))
      pass(5000)
      expect(shownLines()).toHaveLength(50)
      expect(offer()).toBeNull()
    })

    it('a tap on a pane that has this size already, and so draws nothing', () => {
      const onFit = vi.fn()
      const { rerender } = readingWide(onFit)
      rerender(
        draw(
          text(8, 58, (n) => (n < 10 ? wideLine(n) : `line ${n}`)),
          onFit,
        ),
      )
      rerender(
        draw(
          text(10, 60, (n) => `line ${n}`),
          onFit,
        ),
      ) // narrow again, but for the lines kept above
      pass(5000)
      if (offer()) fireEvent.click(offer()!)
      pass(5000)
      expect(shownLines().filter((l) => l?.includes('wide'))).toEqual([])
      expect(offer()).toBeNull()
    })

    it('go when the view is rotated, with no other screen', () => {
      const onFit = vi.fn()
      const { rerender } = readingWide(onFit)
      boxWidth = 400
      act(() => resized!())
      pass(300)
      rerender(draw(output(0, 50), onFit))
      pass(5000)
      expect(shownLines().filter((l) => l?.includes('wide'))).toEqual([])
      expect(offer()).toBeNull()
    })

    it('stay for a fit of the height alone, and are kept again once a fit has settled', () => {
      const onFit = vi.fn()
      const { rerender } = render(draw(output(0, 50), onFit))
      pass(5000)
      const log = screen.getByRole('log')
      log.scrollTop = 200
      fireEvent.scroll(log)
      rerender(draw(output(5, 55), onFit))
      const tall = window.innerHeight
      Object.defineProperty(window, 'innerHeight', { value: tall - 10 * LINE_PX, configurable: true })
      boxHeight -= 10 * LINE_PX
      act(() => resized!())
      pass(300)
      Object.defineProperty(window, 'innerHeight', { value: tall, configurable: true })
      expect(onFit).toHaveBeenCalledTimes(2)
      expect(shownLines()[0]).toBe('line 0')
      rerender(draw(output(6, 56), onFit))
      expect(shownLines()[0]).toBe('line 0')
    })
  })
})
