import { useEffect, useRef, type RefObject } from 'react'

const DRAG_CLICK_MS = 500
const UP = ['touchend', 'touchcancel', 'mouseup']
/** Let go this far (px) over or under the bar, a tab is put back. */
const OFF_PX = 44

/** The click a drag ends with opens no session: the link's own, which a finger always lets go on. Heard on the window:
 *  dnd-kit stops it at the document, before React hears of it, and the browser would still follow the link. Until the
 *  next press or key, or a moment after the finger is lifted: none may come at all. `held`: the drag was called off (the
 *  device turned, another app) with the finger still down. */
export function dropClick(held = false) {
  let timer: ReturnType<typeof setTimeout> | undefined
  const soon = () => void (timer = setTimeout(done, DRAG_CLICK_MS))
  const drop = (e: Event) => {
    e.preventDefault()
    e.stopPropagation()
    done()
  }
  const done = () => {
    clearTimeout(timer)
    window.removeEventListener('click', drop, true)
    for (const type of UP) window.removeEventListener(type, soon, true)
    for (const type of ['pointerdown', 'keydown']) window.removeEventListener(type, done, true)
  }
  if (held) for (const type of UP) window.addEventListener(type, soon, { capture: true, once: true })
  else soon()
  window.addEventListener('click', drop, true)
  for (const type of ['pointerdown', 'keydown']) window.addEventListener(type, done, true)
}

/** Whether a tab let go now is put back, while a finger or the mouse has one `lifted` (not a key): it is off the bar, or a
 *  second finger came. A tab moves sideways only, so dnd-kit would still leave it over another. */
export function usePutBack(bar: RefObject<HTMLElement | null>, lifted: boolean): RefObject<boolean> {
  const back = useRef(false)
  useEffect(() => {
    back.current = false
    if (!lifted) return
    let second = false
    const at = (y: number) => {
      const box = bar.current?.getBoundingClientRect()
      back.current = second || !box || y < box.top - OFF_PX || y > box.bottom + OFF_PX
    }
    const onTouch = (e: TouchEvent) => {
      second ||= e.touches.length > 1
      if (e.touches[0]) at(e.touches[0].clientY)
    }
    const onMouse = (e: MouseEvent) => at(e.clientY)
    const how = { capture: true }
    window.addEventListener('touchstart', onTouch, { capture: true, passive: true })
    window.addEventListener('touchmove', onTouch, { capture: true, passive: true })
    window.addEventListener('mousemove', onMouse, how)
    return () => {
      window.removeEventListener('touchstart', onTouch, how)
      window.removeEventListener('touchmove', onTouch, how)
      window.removeEventListener('mousemove', onMouse, how)
    }
  }, [bar, lifted])
  return back
}
