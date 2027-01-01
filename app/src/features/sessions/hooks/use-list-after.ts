import { useRouterState } from '@tanstack/react-router'
import { startTransition, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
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

/** The list is drawn in pieces, so that a finger or a key in the conversation need not wait for all of it. What else changes
 *  meanwhile starts it anew, and sessions may change all the time: not there by then, it is drawn in one go. */
const LATEST_MS = 1000

/** Not refused for longer: the page on its way may never come (its code hangs). */
const LEAVE_MS = 5000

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

/** Where a chip stands, and whether it is chosen. */
const placeOf = (chip: Element) => {
  const { x, y, width, height } = chip.getBoundingClientRect()
  return [x, y, width, height, chip.querySelector('[data-current="true"]') !== null].join()
}

const keyOf = ({ open }: ListAt) => open && tabKey(open.daemonId, open.sessionId)

/**
 * What the list `pane` shows for the page `at`. That; but a chosen tab whose list is another (its session's group of
 * projects) has its conversation drawn first: until then all of the list is as it was. The new one is
 * drawn beside it, unseen, and changes places with it in one step. Only where
 * it is `beside` the session, and only for the tab: whatever else changes the address, the list shows at once.
 *
 * A press made on the old list and taken up on the new one (the browser was busy drawing it) does nothing: something else
 * has come under the finger. By when it went down, so also for a finger that was still held. Scrolling is the browser's own,
 * the pane's edge does not move, and a key presses what has the focus. Nor is a chip dropped that is what it was: the same
 * one, in the same place, chosen or not as before (a press on the chosen one lets it go, so one that has just become it, or
 * was it until now, has changed its meaning without moving). By the chip, not by where the finger went down: a busy page is
 * told of that after the change too. A row pressed and let go before the change opens its
 * session with the tab's group in the address: rare, nothing is lost.
 */
export function useListAfter(at: ListAt, beside: boolean, pane: RefObject<HTMLElement | null>): ListAt {
  // The page whose list is due: all that is ever queued, as a tab chosen while it waits its turn goes before it, and what is
  // set while drawing (`list`) would then be undone by it. Drawn late, it names a page that is no longer there.
  const [due, setDue] = useState<ListAt | null>(null)
  const [list, setList] = useState({ at, shown: at, late: 0 })
  const key = keyOf(at)
  const chosen = useListFollow((s) => s.to !== null && s.to === key)
  // Something else is chosen, and its address is still to come: what is due may be drawn before that, and is not wanted any more.
  // Left again for the same page, it comes once the router is at rest. Asked only until the list is there: no draw for it after.
  const onScreen = useRef(at)
  const leaving = useRouterState({ select: ({ status }) => due === at && onScreen.current !== at && status === 'pending' })
  const [given, setGiven] = useState<ListAt | null>(null)
  if (list.at !== at) {
    const waits = beside && chosen && keyOf(list.at) !== key && !sameSearch(list.shown.search, at.search)
    setList({ ...list, at, shown: waits ? list.shown : at })
  } else if (due === at && (!leaving || given === at) && list.shown !== at) setList({ at, shown: at, late: list.late + 1 })

  useLayoutEffect(() => void (onScreen.current = list.shown), [list.shown])
  useEffect(() => {
    if (!leaving) return
    const timer = setTimeout(() => setGiven(at), LEAVE_MS)
    return () => clearTimeout(timer)
  }, [leaving, at])

  const waiting = list.shown !== at
  useEffect(() => {
    if (!waiting) return
    const change = () => setDue(at)
    const inPieces = () => startTransition(change)
    const onceDrawn = () => useOnScreen.getState().key === key && inPieces()
    onceDrawn()
    const off = useOnScreen.subscribe(onceDrawn)
    const timers = [setTimeout(inPieces, WAIT_MS), setTimeout(change, LATEST_MS)]
    return () => {
      off()
      timers.forEach(clearTimeout)
    }
  }, [waiting, at, key])

  // Before the paint, and taken back in the commit that changes the list, before the list goes to its session.
  useLayoutEffect(() => {
    if (!waiting) return
    useListFollow.setState({ waits: true })
    return () => useListFollow.setState({ waits: false })
  }, [waiting])

  // The chips of the list as it was. Not at once: their boxes are at hand after the paint, and would be a layout of the page
  // in the middle of the tab's press. No more from the commit that changes the list: it scrolls the chosen chip into view,
  // and is told of that scrolling only later.
  const stood = useRef(new Map<Element, string>())
  useLayoutEffect(() => {
    const el = pane.current
    if (!waiting || !el) return
    let over = false
    const note = () => {
      if (!over) stood.current = new Map([...el.querySelectorAll('[data-chip-id]')].map((chip) => [chip, placeOf(chip)]))
    }
    const scrolled = (e: Event) => void (e.target instanceof Element && e.target.querySelector('[data-chip-id]') && note())
    stood.current = new Map()
    afterFrame(note)
    el.addEventListener('scroll', scrolled, { capture: true, passive: true })
    return () => {
      over = true
      el.removeEventListener('scroll', scrolled, true)
    }
  }, [waiting, pane])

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
      const chip = on.closest('[data-chip-id]')
      if (chip && stood.current.get(chip) === placeOf(chip)) return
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
