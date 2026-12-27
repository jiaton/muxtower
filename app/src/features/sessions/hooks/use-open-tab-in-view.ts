import { useEffect, useRef, type RefObject } from 'react'

/**
 * The open session's tab stays in view in the strip that scrolls: when another session opens (`activeKey`), when its own
 * place changes (`at`: a tab moved, came, went or got wider before it), and when the strip gets another width (a foldable folded or
 * turned, a pane resized). Not otherwise: a reader who scrolled on to other tabs is left there. While a finger is on the
 * strip it waits until that is lifted.
 *
 * Measured at the next frame, before its paint: read during the commit it forced a layout of the whole page in the middle
 * of a switch.
 */
export function useOpenTabInView(strip: RefObject<HTMLElement | null>, activeKey: string | undefined, at: string, shown: boolean) {
  const show = useRef<() => void>(undefined)

  useEffect(() => {
    const el = strip.current
    if (!shown || !el) return
    let frame = 0
    let width = el.clientWidth
    let finger: Node | null = null // what it went down on: a tab gone since hears nothing of its lifting
    let waiting = false
    const bring = () => {
      const tab = el.querySelector<HTMLElement>('[data-tab-active="true"]')
      if (!tab) return
      const [box, its] = [el.getBoundingClientRect(), tab.getBoundingClientRect()]
      const [before, after] = [box.left - its.left, its.right - box.right]
      if (before <= 0 && after <= 0) return
      // Only cut at an edge: no further than that, in the whole pixels WebKit scrolls by, so what was tapped stays under a second tap. Else to the middle.
      if (its.right > box.left && its.left < box.right) el.scrollLeft += after > 0 ? Math.ceil(after) : -Math.ceil(before)
      else el.scrollLeft += its.left - box.left - (el.clientWidth - its.width) / 2
    }
    const later = () => {
      cancelAnimationFrame(frame)
      if (finger && el.contains(finger)) waiting = true
      else frame = requestAnimationFrame(bring)
    }
    show.current = later
    const onTouch = (e: TouchEvent) => {
      finger = e.touches.length ? (e.target as Node) : null
      if (finger || !waiting) return
      waiting = false
      later()
    }
    const resize =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => {
            if (el.clientWidth === width) return
            width = el.clientWidth
            later()
          })
    resize?.observe(el)
    el.addEventListener('touchstart', onTouch, { passive: true })
    for (const type of ['touchend', 'touchcancel'] as const) el.addEventListener(type, onTouch)
    return () => {
      cancelAnimationFrame(frame)
      resize?.disconnect()
      el.removeEventListener('touchstart', onTouch)
      for (const type of ['touchend', 'touchcancel'] as const) el.removeEventListener(type, onTouch)
    }
  }, [strip, shown])

  useEffect(() => show.current?.(), [activeKey, at, shown])
}
