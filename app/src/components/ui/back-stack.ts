import { useEffect, useEffectEvent } from 'react'

/**
 * Back closes the top-most overlay (a dialog, a sheet, a picture shown large, a drawer, the side chat, the
 * palette) instead of leaving the page: every overlay is a layer here, and each open layer has a history entry
 * of its own, at the same address (`pushState`, marked with the layer's id: no navigation for the router, no
 * hashchange). Back pops it, and the popstate closes every layer above the entry it lands on, so nested ones
 * unwind one per Back. A layer closed any other way (X, Esc, a tap outside, a swipe) has its entry taken back,
 * so history fills with nothing stale and the next Back is not swallowed; one closed as another opens in its
 * place (a menu's item opening a dialog, React's double mount in development) hands its entry on instead.
 *
 * Its entry is left where it is when the page changed meanwhile (a link or a navigation closed it, or the
 * router replaced it: a drawer's links do), and an entry left behind like that is stepped over when Back or
 * Forward reaches it with its layer gone. Ids only grow, so an entry's id says which layers are above it.
 * An overlay that will not close when Back asks (a dialog busy with its action) gets a fresh entry, so the next
 * Back does not leave the page under it either.
 *
 * Layer entries share the page's href and copy the router's own state (its key and index): a router blocker or
 * a "can go back" check added later must count them as entries of the same page, not navigations.
 */

/** Marks a history entry pushed for a layer: the layer's id. */
export const LAYER_MARK = 'muxtowerLayer'
/** And how many layers are open on it, itself included (what a test waits on: the entries settled). */
export const DEPTH_MARK = 'muxtowerLayers'
/** How long after a layer closes its entry is taken back: time for a navigation that closed it to land. */
export const TAKE_BACK_MS = 50
/** A link followed inside an overlay this recently closed it: its entry is the router's now. (A link that
 *  opens elsewhere, `target="_blank"`, then X within that time leaves the entry behind: stale, stepped over
 *  when Back reaches it, so it costs nothing visible.) */
const LINK_MS = 1000
/** How long a popstate of our own is waited for before the count of them is forgotten. */
const OURS_MS = 500

interface Layer {
  id: number
  href: string
  close: () => void
  /** Opened while an entry was being taken back: its own is pushed once that Back has landed (`arm`). Pushed before, it is
   *  what the Back leaves, as if the reader had pressed it: a menu opened at once after another shut again by itself. */
  waits?: boolean
}

const open: Layer[] = [] // ascending ids: the top-most last
const released = new Map<number, string>() // closed by the page, its entry maybe still on top: id → href
const asked = new Set<Layer>() // closed by Back, not yet gone: re-armed if still open a frame later
let nextId = 1
let ours = 0 // popstates this caused itself (taking entries back)
let oursTimer: ReturnType<typeof setTimeout> | undefined
let linked = -Infinity // when a link inside an overlay was last followed
let timer: ReturnType<typeof setTimeout> | undefined
let installed = false

/** Of those with an entry. */
const topId = () => open.filter((l) => !l.waits).at(-1)?.id ?? 0
function markOf(state: unknown): number {
  const id = state && typeof state === 'object' ? (state as Record<string, unknown>)[LAYER_MARK] : undefined
  return typeof id === 'number' ? id : 0
}
const marked = (id: number, depth = open.length + 1) => ({ ...(history.state as object | null), [LAYER_MARK]: id, [DEPTH_MARK]: depth })

function onPop(e: PopStateEvent) {
  const at = markOf(e.state) // the entry Back landed on (history.state, as the event has it)
  if (ours) {
    ours--
    // Ours only ever lands at or above every open layer (it takes back entries over them all). Landing under one,
    // the reader's own Back went with it (the two traversals merged into one popstate): handled as theirs.
    // On an entry above them all whose layer is gone (a menu's, whose item opened the dialog just closed before the menu
    // itself was gone): that one is taken back too, else the next Back would do nothing but leave it.
    if (topId() < at) {
      released.clear() // its own wait, still running, would take it back once more, off the page
      return stepBack(1)
    }
    if (topId() === at) return arm()
  }
  released.clear()
  const closing: Layer[] = []
  while (open.length && topId() > at) closing.push(open.pop()!)
  for (const layer of closing) {
    asked.add(layer)
    layer.close()
  }
  if (closing.length) afterFrame(rearm)
  // An entry whose layer is gone (left behind by a link, a route change, a layer closed under another): it
  // shows nothing, so it is stepped over (Forward onto one comes back).
  if (at && !open.some((l) => l.id === at)) history.back()
}

/** The entries of the layers that waited for one of ours to land. */
function arm() {
  if (ours) return
  open.forEach((layer, i) => {
    if (!layer.waits) return
    layer.waits = false
    layer.href = location.href
    history.pushState(marked(layer.id, i + 1), '', location.href)
  })
}

/** Layers Back closed whose overlay is still open (it refused: busy with its action): a fresh entry each, in
 *  their order, so the next Back asks again rather than leaving the page under them. */
function rearm() {
  const still = [...asked].sort((a, b) => a.id - b.id)
  asked.clear()
  for (const layer of still) {
    layer.id = nextId++
    layer.href = location.href
    layer.waits = false
    history.pushState(marked(layer.id), '', location.href)
    open.push(layer)
  }
}

const afterFrame = (fn: () => void) =>
  typeof requestAnimationFrame === 'function' ? requestAnimationFrame(() => setTimeout(fn, 0)) : setTimeout(fn, 16)

function onClick(e: MouseEvent) {
  const el = e.target instanceof Element ? e.target : null
  if (el?.closest('[data-drawer] a[href], [role="dialog"] a[href], [role="menu"] a[href]')) linked = performance.now()
}

function install() {
  if (installed || typeof window === 'undefined') return
  installed = true
  window.addEventListener('popstate', onPop)
  document.addEventListener('click', onClick, true) // before the link's own handler navigates
}

/** The entries of layers closed by the page that are still on top of history, taken back in one go. */
function takeBack() {
  timer = undefined
  const top = topId()
  const ids = [...released.keys()].filter((id) => id > top)
  const at = markOf(history.state)
  const href = released.get(at)
  released.clear()
  if (!ids.length || href === undefined || !ids.includes(at) || location.href !== href) return
  if (performance.now() - linked < LINK_MS) return
  stepBack(ids.length)
}

/** Back by the stack itself, over `entries` of layers that are gone: its popstate is ours. */
function stepBack(entries: number) {
  ours++
  clearTimeout(oursTimer)
  // One that never came (merged into another) is not waited for.
  oursTimer = setTimeout(() => {
    ours = 0
    arm()
  }, OURS_MS)
  if (entries === 1) history.back()
  else history.go(-entries)
}

/** Opens a layer: its entry pushed (or a just-closed layer's, still on top, taken over). `close` is called
 *  when Back pops it; the returned function is for closing it any other way (and once Back closed it, does
 *  nothing). */
export function openLayer(close: () => void): () => void {
  install()
  const layer: Layer = { id: nextId++, href: location.href, close }
  const at = markOf(history.state)
  if (ours) layer.waits = true
  else if (released.get(at) === location.href && at > topId()) {
    released.clear() // any below it are under this one now: stale, stepped over when reached
    history.replaceState(marked(layer.id), '', location.href)
  } else {
    released.clear()
    history.pushState(marked(layer.id), '', location.href)
  }
  open.push(layer)
  return () => release(layer)
}

function release(layer: Layer) {
  asked.delete(layer) // gone as Back asked
  const i = open.indexOf(layer)
  if (i < 0) return // Back closed it
  open.splice(i, 1)
  if (layer.waits) return // no entry yet
  released.set(layer.id, layer.href)
  timer ??= setTimeout(takeBack, TAKE_BACK_MS)
}

/** While `open`, the overlay is a layer: Back calls `close` (which must close it) instead of leaving the page.
 *  Closed otherwise, its entry is taken back. */
export function useBackLayer(isOpen: boolean, close: () => void) {
  const onBack = useEffectEvent(close)
  useEffect(() => {
    if (!isOpen) return
    return openLayer(() => onBack())
  }, [isOpen])
}

/** While mounted, its overlay is a layer: put inside content that is mounted only while open (a Radix dialog's
 *  or menu's), so the overlay's own open state need not be known here. Renders nothing. */
export function BackLayer({ close }: { close: () => void }) {
  useBackLayer(true, close)
  return null
}

/** How many layers are open (for tests and diagnostics). */
export const openLayers = () => open.length

/** Forgets every layer and listener: tests only. */
export function resetBackStack() {
  open.length = 0
  released.clear()
  asked.clear()
  ours = 0
  clearTimeout(oursTimer)
  linked = -Infinity
  if (timer) clearTimeout(timer)
  timer = undefined
  if (installed) {
    window.removeEventListener('popstate', onPop)
    document.removeEventListener('click', onClick, true)
  }
  installed = false
}
