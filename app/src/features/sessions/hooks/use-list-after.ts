import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { create } from 'zustand'
import { afterFrame } from '@/components/ui/gesture'
import { useListFollow } from '../follow-store'
import { sameSearch, type ListSearch } from '../model/search'
import { tabKey } from '../model/tabs'

/** What decides what the list shows: the address. */
export interface ListAt {
  search: ListSearch
  open?: { daemonId: string; sessionId: string }
}

/** A conversation not drawn by then (it still loads, or its session is gone) is not waited for. */
const WAIT_MS = 500

/** No press is dropped later than this after the list's change: whatever its clock says, or a frame that never came. */
const DROP_MS = 3000

/** The session whose conversation, or terminal, is on the screen (`tabKey`). */
const useOnScreen = create<{ key: string | null }>()(() => ({ key: null }))

/** The session page says so: `drawn`, its conversation or terminal is. Known once painted, so that what waits for it does
 *  not come before it after all. */
export function useSayDrawn(daemonId: string, sessionId: string, drawn: boolean) {
  useEffect(() => {
    if (!drawn) return
    let left = false
    afterFrame(() => left || useOnScreen.setState({ key: tabKey(daemonId, sessionId) }))
    return () => {
      left = true
      useOnScreen.setState({ key: null })
    }
  }, [daemonId, sessionId, drawn])
}

const keyOf = ({ open }: ListAt) => open && tabKey(open.daemonId, open.sessionId)

/**
 * What the list `pane` shows for the page `at`. That; but a chosen tab whose list is another (its session's group of
 * projects) has its conversation drawn first: until then all of the list is as it was, then changes in one step. Only where
 * it is `beside` the session, and only for the tab: whatever else changes the address, the list shows at once.
 *
 * A press made on the old list and taken up on the new one (the browser was busy drawing it) does nothing: something else
 * has come under the finger. By when it went down, so also for a finger that was still held. Scrolling is the browser's own,
 * the pane's edge does not move, and a key presses what has the focus. A row pressed and let go before the change opens its
 * session with the tab's group in the address: rare, nothing is lost.
 */
export function useListAfter(at: ListAt, beside: boolean, pane: RefObject<HTMLElement | null>): ListAt {
  const [list, setList] = useState({ at, shown: at, late: 0 })
  const key = keyOf(at)
  const chosen = useListFollow((s) => s.to !== null && s.to === key)
  const drawn = useOnScreen((s) => s.key !== null && s.key === key)
  if (list.at !== at) {
    const waits = beside && chosen && keyOf(list.at) !== key && !sameSearch(list.shown.search, at.search)
    setList({ ...list, at, shown: waits ? list.shown : at })
  } else if (list.shown !== at && drawn) setList({ at, shown: at, late: list.late + 1 })

  const waiting = list.shown !== at
  useEffect(() => {
    if (!waiting) return
    const timer = setTimeout(() => setList((l) => (l.at === at ? { at, shown: at, late: l.late + 1 } : l)), WAIT_MS)
    return () => clearTimeout(timer)
  }, [waiting, at])

  // Before the paint, and taken back in the commit that changes the list, before the list goes to its session.
  useLayoutEffect(() => {
    if (!waiting) return
    useListFollow.setState({ waits: true })
    return () => useListFollow.setState({ waits: false })
  }, [waiting])

  /** When the list last changed so: drawn, and as the reader saw it (once painted). */
  const drawnAt = useRef(-Infinity)
  const changed = useRef(0)
  useLayoutEffect(() => {
    if (!list.late) return
    drawnAt.current = performance.now()
    changed.current = Infinity
    afterFrame(() => (changed.current = performance.now()))
  }, [list.late])
  useEffect(() => {
    let down: PointerEvent | undefined
    const old = (e: Event) => {
      if (e.type === 'pointerdown') down = e as PointerEvent
      if (e instanceof PointerEvent && e.type === 'click' && !e.pointerType) return false // a key's, a screen reader's
      if (performance.now() - drawnAt.current > DROP_MS) return false
      // Its own press may never have been told: a page too busy to answer a finger gets the click alone.
      const pressed = e instanceof PointerEvent && down?.pointerId === e.pointerId ? down : e
      return Math.min(pressed.timeStamp, e.timeStamp) < changed.current
    }
    const drop = (e: Event) => {
      const on = e.target instanceof Element && pane.current?.contains(e.target) ? e.target : null
      if (!on || !old(e) || on.closest('[role="separator"]')) return
      e.stopPropagation()
      if (e.type === 'click' || e.type === 'contextmenu') e.preventDefault()
    }
    for (const type of PRESSES) window.addEventListener(type, drop, { capture: true, passive: type === 'touchstart' })
    return () => {
      for (const type of PRESSES) window.removeEventListener(type, drop, true)
    }
  }, [pane])
  return list.shown
}

const PRESSES = ['pointerdown', 'mousedown', 'touchstart', 'click', 'contextmenu']
