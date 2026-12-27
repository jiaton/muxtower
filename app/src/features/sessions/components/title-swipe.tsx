import { useRouter } from '@tanstack/react-router'
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react'
import { axisOf, holdScroll, landCurve, landing, LAND_EASE, Speed } from '@/components/ui/gesture'
import { PassingTitle } from '@/components/ui/pane'
import { useReducedMotion } from '@/components/ui/sortable'
import { tabKey } from '../model/tabs'

const EDGE_PX = 24 // from the screen's sides the browser's own Back begins
const GAP_PX = 24 // between the two names
const GIVE = 0.25 // of the finger's way, where there is no tab that way ...
const GIVE_PX = 24 // ... and no further

interface Swipe {
  /** The header the finger came down on. */
  header: HTMLElement
  id: number
  x: number
  y: number
  axis?: 'x'
  dx: number
  speed: Speed
  /** The session shown as it began, and the tabs beside it. */
  from: string | undefined
  next: string | undefined
  previous: string | undefined
}

/** What is drawn over the title while it moves: the name coming in from one side; and `from`, the name going out, where
 *  the header does not show that session yet. */
interface Names {
  box: { left: number; top: number; width: number; height: number; line: number }
  coming?: string
  side: 1 | -1
  from?: string
}

/** The session the address is at: the one on its way, while its page is not drawn yet. */
const sessionAt = (path: string): string | undefined => {
  const at = /^\/d\/([^/]+)\/s\/([^/]+)/.exec(path)
  return at ? tabKey(decodeURIComponent(at[1]!), decodeURIComponent(at[2]!)) : undefined
}

const titleOf = (within: HTMLElement | null) => within?.querySelector<HTMLElement>('[data-title-swipe] [data-title-block]') ?? null
const boxOf = (title: HTMLElement): Names['box'] => {
  const { left, top, width, height } = title.getBoundingClientRect()
  return { left, top, width, height, line: title.children[0]!.getBoundingClientRect().height }
}
const sameBox = (a: Names['box'], b: Names['box']) => (Object.keys(b) as (keyof Names['box'])[]).every((k) => a[k] === b[k])
const lines = (title: HTMLElement | null) => (title ? ([...title.children] as HTMLElement[]) : [])

/**
 * A finger drawn sideways along the open session's title bar goes to the tab beside it: to the left the next one, to the
 * right the one before, in the tabs' order (`ids`), also where no tabs show. The title follows the finger, the other's name
 * comes in; past a third of the title, or quickly let go, the session changes as the finger lifts, else the title goes back.
 * From a session that is no tab: the first one, or the last. No further than the first and the last.
 *
 * It begins on the title, its state and its second line, the ⓘ there included (its 40 px lie over both lines, elsewhere for
 * each session), which a swipe does not press; not on another button, nor by the screen's edge. Its listeners are on
 * `page`, which outlives the header (another for each session), the finger's own on what it came down on: that hears it to
 * its end, also once it is gone. The tab beside is counted from the address, so a second swipe goes on from the first.
 */
export function TitleSwipe({
  page,
  ids,
  nameOf,
  open,
  onChoose,
}: {
  page: RefObject<HTMLElement | null>
  ids: string[]
  nameOf: (key: string) => string
  /** The session whose page is drawn (`tabKey`). */
  open: string | undefined
  onChoose: (key: string) => void
}) {
  const router = useRouter()
  const still = useReducedMotion()
  const [names, setNames] = useState<Names | null>(null)
  const coming = useRef<HTMLSpanElement>(null)
  const going = useRef<HTMLSpanElement>(null)
  const swipe = useRef<Swipe | null>(null)
  /** Let go, on its way to a rest: ends the drawing at it. */
  const landed = useRef<{ inner: Animation; ends: number } | null>(null)

  const shown = useRef(names)
  useLayoutEffect(() => {
    shown.current = names
  }, [names])

  const now = useRef({ ids, nameOf, open, onChoose, still })
  useLayoutEffect(() => {
    now.current = { ids, nameOf, open, onChoose, still }
  })

  // Where the names and the title stand for the finger, before each paint that shows other names.
  const place = useCallback((title: HTMLElement | null, dx: number, names: Names) => {
    const out = names.coming === undefined ? Math.sign(dx) * Math.min(GIVE_PX, Math.abs(dx) * GIVE) : dx
    if (title) {
      title.style.overflowX = 'clip'
      for (const line of lines(title)) {
        line.style.transform = `translateX(${out}px)`
        line.style.visibility = names.from === undefined ? '' : 'hidden'
      }
    }
    if (going.current) going.current.style.transform = `translateX(${out}px)`
    if (coming.current) coming.current.style.transform = `translateX(${out + names.side * (names.box.width + GAP_PX)}px)`
  }, [])
  useLayoutEffect(() => {
    if (names && swipe.current?.axis) place(titleOf(page.current), swipe.current.dx, names)
  }, [names, page, place])

  /** The title as it is, nothing over it. */
  const rest = useCallback((title: HTMLElement | null) => {
    landed.current = null
    if (title) title.style.overflowX = ''
    // The names' too: the next swipe may draw them in the same elements, which what is over would hold where it ended.
    for (const el of [...lines(title), coming.current, going.current]) for (const a of el?.getAnimations?.() ?? []) a.cancel()
    for (const line of lines(title)) line.style.transform = line.style.visibility = ''
    setNames(null)
  }, [])

  /** A swipe let go that went on is over: at rest if the address is at the session shown (there and back again, or it went
   *  nowhere). Else its page is still to come, and takes the names away (below). */
  const settle = useCallback(() => {
    const landing = landed.current
    if (!landing || swipe.current?.axis || landing.ends > performance.now() + 1) return
    if (sessionAt(router.latestLocation.pathname) === now.current.open) rest(titleOf(page.current))
  }, [page, rest, router])
  useEffect(() => router.subscribe('onResolved', settle), [router, settle]) // the address, moved after it had landed

  // The other session's page is there: its own title goes on from where its name was, and takes that one's place.
  const was = useRef(open)
  useLayoutEffect(() => {
    if (was.current === open) return
    was.current = open
    const [title, landing, g] = [titleOf(page.current), landed.current, swipe.current]
    if (g?.axis) return setNames((n) => n && { ...n, from: g.from === open ? undefined : n.from }) // a finger is on it again
    if (!landing || !coming.current) return rest(title)
    const at = new DOMMatrixReadOnly(getComputedStyle(coming.current).transform).m41
    const left = landing.ends - performance.now()
    rest(title)
    if (!title || left <= 0 || Math.abs(at) < 1) return
    title.style.overflowX = 'clip'
    const moves = lines(title).map((line) =>
      line.animate([{ transform: `translateX(${at}px)` }, {}], { duration: left, easing: LAND_EASE }),
    )
    if (moves[0]) moves[0].onfinish = moves[0].oncancel = () => (title.style.overflowX = '')
  }, [open, page, rest])

  useEffect(() => {
    const root = page.current
    if (!root) return
    let release = () => {}

    const start = (e: TouchEvent) => {
      if (swipe.current) return end() // a second finger: no swipe
      const [touch, target] = [e.touches[0]!, e.target as Element]
      const header = target.closest<HTMLElement>('[data-title-swipe]')
      const control = target.closest('button, a, input, [role="button"]')
      if (!header || e.touches.length > 1 || (control && !control.matches('[data-swipe-too]'))) return
      if (touch.clientX < EDGE_PX || touch.clientX > window.innerWidth - EDGE_PX) return
      const { ids } = now.current
      const from = sessionAt(router.latestLocation.pathname)
      if (!ids.some((key) => key !== from)) return
      const at = from === undefined ? -1 : ids.indexOf(from)
      const [next, previous] = at < 0 ? [ids[0], ids.at(-1)] : [ids[at + 1], ids[at - 1]]
      const speed = new Speed()
      speed.add(touch.clientX, e.timeStamp)
      const g: Swipe = { header, id: touch.identifier, x: touch.clientX, y: touch.clientY, dx: 0, speed, from, next, previous }
      swipe.current = g
      // `move` first: the very move that tells the swipe is held too (`use-sidebar-pull.ts` says why).
      target.addEventListener('touchmove', move as EventListener, { passive: true })
      const letGo = holdScroll(target as HTMLElement, () => g.axis === 'x')
      target.addEventListener('touchend', end as EventListener, { passive: false })
      target.addEventListener('touchcancel', cancel)
      release = () => {
        letGo()
        target.removeEventListener('touchmove', move as EventListener)
        target.removeEventListener('touchend', end as EventListener)
        target.removeEventListener('touchcancel', cancel)
        swipe.current = null
      }
    }

    const move = (e: TouchEvent) => {
      const g = swipe.current
      const touch = [...e.changedTouches].find((t) => t.identifier === g?.id)
      if (!g || !touch) return
      g.dx = touch.clientX - g.x
      g.speed.add(touch.clientX, e.timeStamp)
      const began = !g.axis
      if (began) {
        const axis = axisOf(g.dx, touch.clientY - g.y)
        if (axis === 'y') return release()
        if (!axis) return
        g.axis = 'x'
      }
      const { still, nameOf, open } = now.current
      if (still) return
      const side = g.dx < 0 ? 1 : -1
      const key = side > 0 ? g.next : g.previous
      const title = titleOf(root)
      if (!title) return
      if (began) rest(title) // what the swipe before left on its way
      const box = boxOf(title)
      setNames((n) => {
        if (n && !began && n.side === side && sameBox(n.box, box)) return n
        const from = g.from !== undefined && g.from !== open ? nameOf(g.from) : undefined
        return { box, side, coming: key && nameOf(key), from }
      })
      if (shown.current) place(title, g.dx, shown.current)
    }
    // Folded or unfolded, or turned, under the finger: the title is elsewhere, and as wide as it now is.
    const resized = () => {
      const title = titleOf(root)
      if (title && swipe.current?.axis) setNames((n) => n && { ...n, box: boxOf(title) })
      else if (landed.current) rest(title)
    }

    const end = (e?: TouchEvent) => {
      const g = swipe.current
      if (!g) return
      const names = shown.current
      release()
      if (g.axis !== 'x') return
      if (e?.cancelable) e.preventDefault() // no tap on what it began on, however little it moved in the end
      const title = titleOf(root)
      const width = title?.getBoundingClientRect().width ?? root.clientWidth
      const speed = g.speed.get(e?.timeStamp)
      const [to, key] = [landing(g.dx, speed, g.dx), g.dx < 0 ? g.next : g.previous]
      const goes =
        e !== undefined &&
        key !== undefined &&
        now.current.ids.includes(key) &&
        Math.sign(to) === Math.sign(g.dx) &&
        Math.abs(to) >= width / 3
      if (names) land(title, names, g.dx, speed, goes)
      else rest(title)
      if (goes) now.current.onChoose(key)
      settle()
    }
    const cancel = () => end()

    /** The names go on to their place, or back, from where the finger left them. */
    const land = (title: HTMLElement | null, names: Names, dx: number, speed: number, goes: boolean) => {
      const full = names.box.width + GAP_PX
      const from = names.coming === undefined ? Math.sign(dx) * Math.min(GIVE_PX, Math.abs(dx) * GIVE) : dx
      const to = goes ? -names.side * full : 0
      const { ms, ease } = landCurve(to - from, speed)
      const slide = (el: HTMLElement | null, by: number) =>
        el?.animate?.([{ transform: `translateX(${from + by}px)` }, { transform: `translateX(${to + by}px)` }], {
          duration: ms,
          easing: ease,
          fill: 'forwards',
        })
      const placed = lines(title)[0]?.style.transform
      const [own] = lines(title).map((line) => slide(line, 0))
      const [out, into] = [slide(going.current, 0), slide(coming.current, names.side * full)]
      // By the first or the last tab there may be no name to draw: the title alone goes back.
      const inner = into ?? out ?? (placed && names.coming === undefined && names.from === undefined ? own : undefined)
      if (!inner) return rest(title) // let go before the names were drawn
      const mine = { inner, ends: performance.now() + ms }
      landed.current = mine
      inner.onfinish = () => landed.current === mine && (goes ? settle() : rest(titleOf(root)))
    }

    root.addEventListener('touchstart', start, { passive: true })
    const size = typeof ResizeObserver === 'function' ? new ResizeObserver(resized) : undefined
    size?.observe(root)
    return () => {
      root.removeEventListener('touchstart', start)
      size?.disconnect()
      release()
      rest(titleOf(root))
    }
  }, [page, router, place, rest, settle])

  if (!names) return null
  const { left, top, width, height, line } = names.box
  return (
    <div
      aria-hidden
      data-component="title swipe"
      className="pointer-events-none fixed z-1 overflow-hidden"
      style={{ left, top, width, height }}
    >
      {names.from === undefined ? null : (
        <PassingTitle ref={going} height={line}>
          {names.from}
        </PassingTitle>
      )}
      {names.coming === undefined ? null : (
        <PassingTitle ref={coming} height={line}>
          {names.coming}
        </PassingTitle>
      )}
    </div>
  )
}
