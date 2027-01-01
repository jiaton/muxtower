import { render } from '@testing-library/react'
import { useRef } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { readViewportMetrics, useAppViewport } from './use-app-viewport'

class FakeVisualViewport extends EventTarget {
  height: number
  offsetTop: number
  scale: number
  constructor(height = 844, offsetTop = 0, scale = 1) {
    super()
    this.height = height
    this.offsetTop = offsetTop
    this.scale = scale
  }
}

function Harness() {
  const ref = useRef<HTMLDivElement>(null)
  useAppViewport(ref)
  return <div ref={ref} data-testid="shell" />
}
const shell = () => document.querySelector<HTMLElement>('[data-testid="shell"]')!

describe('readViewportMetrics', () => {
  it('returns null when visualViewport is unavailable or non-positive', () => {
    expect(readViewportMetrics({} as Window)).toBeNull()
    expect(readViewportMetrics({ visualViewport: new FakeVisualViewport(0, 0, 1) } as unknown as Window)).toBeNull()
  })

  it('returns rounded height and non-negative top offset at 1x scale', () => {
    const vv = new FakeVisualViewport(512.6, 24.4, 1)
    expect(readViewportMetrics({ visualViewport: vv } as unknown as Window)).toEqual({ height: 513, top: 24 })
    const neg = new FakeVisualViewport(844, -8, 1)
    expect(readViewportMetrics({ visualViewport: neg } as unknown as Window)).toEqual({ height: 844, top: 0 })
  })

  it('reports zoomed while pinch-zoomed so zooming does not crush the shell', () => {
    const vv = new FakeVisualViewport(422, 100, 2)
    expect(readViewportMetrics({ visualViewport: vv } as unknown as Window)).toBe('zoomed')
  })
})

describe('useAppViewport', () => {
  const originalVV = Object.getOwnPropertyDescriptor(window, 'visualViewport')
  const originalScrollTo = window.scrollTo
  const originalScrollY = Object.getOwnPropertyDescriptor(window, 'scrollY')

  afterEach(() => {
    vi.useRealTimers()
    if (originalVV) Object.defineProperty(window, 'visualViewport', originalVV)
    else delete (window as unknown as Record<string, unknown>).visualViewport
    window.scrollTo = originalScrollTo
    if (originalScrollY) Object.defineProperty(window, 'scrollY', originalScrollY)
  })

  it('pins the shell to visualViewport across keyboard open, dismiss, and scroll drift', () => {
    vi.useFakeTimers()
    const vv = new FakeVisualViewport(844, 0, 1)
    Object.defineProperty(window, 'visualViewport', { value: vv, configurable: true })
    const scrollTo = vi.fn()
    window.scrollTo = scrollTo
    let scrollY = 0
    Object.defineProperty(window, 'scrollY', { get: () => scrollY, configurable: true })

    const { unmount } = render(<Harness />)
    expect(shell().style.height).toBe('844px')
    expect(shell().style.top).toBe('0px')

    // iOS keyboard opens and pans the visual viewport down.
    vv.height = 510
    vv.offsetTop = 334
    vv.dispatchEvent(new Event('resize'))
    expect(shell().style.height).toBe('510px')
    expect(shell().style.top).toBe('334px')

    // Pinch-zoom should not overwrite the unzoomed layout height.
    vv.scale = 1.8
    vv.height = 300
    vv.dispatchEvent(new Event('resize'))
    expect(shell().style.height).toBe('510px')

    // Keyboard dismisses after focusout with stray document scrollY left behind by iOS WebKit.
    vv.scale = 1
    vv.height = 844
    vv.offsetTop = 0
    scrollY = 120
    document.dispatchEvent(new FocusEvent('focusout'))
    vi.advanceTimersByTime(150)
    expect(shell().style.height).toBe('844px')
    expect(shell().style.top).toBe('0px')
    expect(scrollTo).toHaveBeenCalledWith(0, 0)

    unmount()
  })

  // What the root is given, every element of the page inherits: each is worked out again at each new size.
  it('gives a new size to the shell alone, and nothing to the root', () => {
    const vv = new FakeVisualViewport(838, 0, 1)
    Object.defineProperty(window, 'visualViewport', { value: vv, configurable: true })
    window.scrollTo = vi.fn()
    const { unmount } = render(<Harness />)
    const root = document.documentElement.style.cssText
    vv.height = 914
    vv.dispatchEvent(new Event('resize'))
    expect(shell().style.height).toBe('914px')
    expect(document.documentElement.style.cssText).toBe(root)
    expect(root).not.toContain('px')
    unmount()
  })

  it('a phone turned while zoomed in has its new size once zoomed out', () => {
    const vv = new FakeVisualViewport(844, 0, 1)
    Object.defineProperty(window, 'visualViewport', { value: vv, configurable: true })
    window.scrollTo = vi.fn()
    const { unmount } = render(<Harness />)
    Object.assign(vv, { scale: 2, height: 195, offsetTop: 40 })
    window.dispatchEvent(new Event('orientationchange'))
    expect(shell().style.height).toBe('844px')
    Object.assign(vv, { scale: 1, height: 390, offsetTop: 0 })
    vv.dispatchEvent(new Event('resize'))
    expect(shell().style.height).toBe('390px')
    expect(shell().style.top).toBe('0px')
    unmount()
  })

  it('re-syncs after visibilitychange and pageshow (returning to an iOS standalone PWA)', () => {
    const vv = new FakeVisualViewport(844, 0, 1)
    Object.defineProperty(window, 'visualViewport', { value: vv, configurable: true })
    window.scrollTo = vi.fn()

    const { unmount } = render(<Harness />)
    vv.height = 852
    vv.offsetTop = 0
    window.dispatchEvent(new Event('pageshow'))
    expect(shell().style.height).toBe('852px')

    vv.height = 844
    document.dispatchEvent(new Event('visibilitychange'))
    expect(shell().style.height).toBe('844px')
    unmount()
  })
})
