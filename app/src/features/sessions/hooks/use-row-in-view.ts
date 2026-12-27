import { useCallback, useEffect, useMemo, useRef, type MouseEvent, type RefObject } from 'react'
import { useListFollow } from '../follow-store'
import { placeKey } from '../model/tabs'
import { scrollerOf } from './use-fold-anchor'

/** What the reader used the list with. */
export type Used = Pick<Event, 'type' | 'target'>

/** The keys that scroll what was pressed last. */
const SCROLL_KEYS = ['PageUp', 'PageDown', 'Home', 'End', 'ArrowUp', 'ArrowDown', ' ']

/**
 * The open session's row (`selectedKey`) comes into view when it changes (a click, Back or Forward, a key, a
 * notification), once per selection and as soon as its row is drawn (the list may still be loading); only when it is
 * off screen (`nearest`: no jump when it already shows), a sticky header's room kept above it (the row's scroll margin).
 *
 * Not when the reader used the list since: after it was opened, or after the click on its row or tab that opened it (the
 * selection comes only once the session's page has loaded). They may have scrolled on or opened a menu, which a jump
 * back would take from under them, however late the row is drawn. A use of a list about to be replaced whole for a chosen
 * tab (`ListFollow.waits`) is none of the one to come.
 *
 * While the list is `settling` (`useSettling`: the owner's order of projects, or the chips over it, still on their way)
 * the row is kept in view through each draw, the one that ends it included. The browser's own scroll anchoring is off for
 * that long: it would follow whatever stood at the top to its new place. It ends for good when the reader uses the list
 * (the keyboard's focus coming into it is a use then too), or opens another session.
 *
 * `watch` goes on the list's root, to know of both (`useBoxUsed`: the rest of the box that scrolls it); `onUsed` hears of
 * each use too, with its event (the same function at each draw). `wentTo`: the session the list was just scrolled to
 * (`useFollowedGroup`). It is not brought into view once more: its row may still be sliding there.
 */
export function useRowInView(
  root: RefObject<HTMLElement | null>,
  selectedKey: string | undefined,
  onUsed?: (e: Used) => void,
  wentTo?: RefObject<string | undefined>,
  settling = false,
) {
  const shown = useRef<string | undefined>(undefined)
  const last = useRef(selectedKey)
  /** Whether the open session's row is kept in view through the draws of a list that settles. */
  const keep = useRef<'not yet' | 'on' | 'over'>('not yet')
  /** The box whose anchoring is off for it. */
  const unanchored = useRef<HTMLElement | null>(null)
  const anchor = useCallback(() => {
    unanchored.current?.style.removeProperty('overflow-anchor')
    unanchored.current = null
  }, [])
  const letGo = useCallback(() => {
    keep.current = 'over'
    anchor()
  }, [anchor])
  useEffect(() => anchor, [anchor])
  /** The list was used since the session was opened. */
  const usedSince = useRef(false)
  /** The session (`placeKey`) whose row or tab was clicked last, and whether the list was used since; until it, or another, is open. */
  const opening = useRef<{ key: string; used: boolean } | null>(null)

  useEffect(() => {
    if (last.current !== selectedKey) {
      const [was, place] = [placeKey(last.current), placeKey(selectedKey)]
      last.current = selectedKey
      shown.current = undefined // another selection: its row is brought again, whatever was open in between
      // The same session by its other name (its hub gone away, or back) is no other: what was used since stays so.
      if (place !== was) {
        // Another session opened instead (its row listed or not): the click is over, and says nothing of a later opening.
        usedSince.current = opening.current !== null && opening.current.key === place && opening.current.used
        opening.current = null
        letGo()
      }
    }
    if (wentTo) {
      if (wentTo.current === selectedKey) shown.current = selectedKey
      wentTo.current = undefined
    }
    const row =
      selectedKey && (shown.current !== selectedKey || keep.current === 'on')
        ? root.current?.querySelector<HTMLElement>(`[data-row="${selectedKey.replace(/["\\]/g, '\\$&')}"]`)
        : null
    if (row) {
      shown.current = selectedKey
      if (!usedSince.current) {
        row.scrollIntoView?.({ block: 'nearest' })
        if (settling && keep.current !== 'over') {
          keep.current = 'on'
          unanchored.current = scrollerOf(root.current)
          unanchored.current?.style.setProperty('overflow-anchor', 'none')
        }
      }
    }
    if (!settling) letGo() // after the scroll: the browser then holds the place the row came to
  })

  const used = useCallback(
    (e: Used) => {
      letGo()
      if (!useListFollow.getState().waits) {
        usedSince.current = true
        if (opening.current) opening.current.used = true
      }
      onUsed?.(e)
    },
    [onUsed, letGo],
  )
  const focused = useCallback(
    (e: Event) => {
      if (keep.current !== 'over' && e.target instanceof Element && e.target.matches(':focus-visible')) used(e)
    },
    [used],
  )
  useBoxUsed(root, used, focused)
  // A tab chosen, once more too: its session is on its way, as after a click on its row.
  useEffect(
    () =>
      useListFollow.subscribe((now, was) => {
        if (!now.to || now.to === was.to) return
        opening.current = { key: now.to, used: false }
        if (now.to === placeKey(last.current)) usedSince.current = false // the open one's own
      }),
    [],
  )
  return useMemo(
    () => ({
      onClickCapture: (e: MouseEvent) => {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return // opened elsewhere
        const row = (e.target as Element).closest('[data-row-link]')?.closest<HTMLElement>('[data-row]')
        if (row) opening.current = { key: placeKey(row.dataset.row)!, used: false }
      },
      onPointerDownCapture: used,
      onKeyDownCapture: used,
      onWheelCapture: used,
      onTouchMoveCapture: used,
    }),
    [used],
  )
}

/**
 * Tells of what the list's root does not hear: its uses on the rest of the box that scrolls it. A press on its scrollbar
 * is one on the box itself, and the only sign of a drag but the scrolling, which alone says nothing: the app scrolls the
 * list too, and so does a changed layout. So a scroll counts only while the scrollbar is held. A key that scrolls the
 * list goes to the page's body when what was pressed last, in the list, takes no focus. `focused` hears of the focus
 * coming anywhere into the box: what stands over the list (an alert) too.
 */
function useBoxUsed(root: RefObject<HTMLElement | null>, used: (e: Used) => void, focused: (e: Event) => void) {
  useEffect(() => {
    const box = scrollerOf(root.current)
    if (!box) return
    let pressed = false // the last press was in the box
    let held = false // its scrollbar is
    const onPress = (e: Event) => {
      pressed = e.target instanceof Node && box.contains(e.target)
      held = e.target === box
      if (pressed) used(e)
    }
    const onKey = (e: Event) => {
      if (pressed && e.target === document.body && SCROLL_KEYS.includes((e as KeyboardEvent).key)) used(e)
    }
    const onScroll = (e: Event) => held && used(e)
    const letGo = () => (held = false)
    const heard: [EventTarget, string, (e: Event) => void][] = [
      [window, 'pointerdown', onPress],
      [window, 'pointerup', letGo],
      [window, 'pointercancel', letGo],
      [window, 'pointermove', (e) => (e as PointerEvent).buttons === 0 && letGo()], // let go unheard, outside the window
      [window, 'keydown', onKey],
      [box, 'wheel', used],
      [box, 'touchmove', used],
      [box, 'scroll', onScroll],
      [box, 'focusin', focused],
    ]
    const how = { capture: true, passive: true }
    for (const [on, type, listener] of heard) on.addEventListener(type, listener, how)
    return () => {
      for (const [on, type, listener] of heard) on.removeEventListener(type, listener, how)
    }
  }, [root, used, focused])
}
