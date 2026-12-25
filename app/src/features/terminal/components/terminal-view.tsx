import { ArrowDown, MoveHorizontal } from 'lucide-react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { countRender } from '@/lib/diagnostics'
import { onFontsLoaded } from '@/lib/fonts'
import { paneDrag } from '@/lib/layout-prefs'
import { TOUCH_QUERY } from '@/lib/use-media-query'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { ansiToLines } from '@/lib/ansi'
import { MAX_ROWS } from '../hooks/use-session-terminal'
import { align, collapseGap } from '../lines'
import { useTerminalPrefs } from '../store'
import { Spinner } from '@/components/ui/indicators'
import { look } from '@/components/ui/intents'
import { FitGuard, StableHeight, fitLine, frameOf, watchFrame, type FrameChange } from '../fit-guard'
import { rowPx } from '../geometry'
import { useDevicePixelRatio } from '../hooks/use-device-pixel-ratio'

interface Props {
  ansi: string | undefined
  fontSize: number
  /** Asked when the reader nears the top and older output may exist. */
  onNeedMore?: () => void
  loadingMore?: boolean
  /** Called with the cols/rows that fit this view (only when fitting). */
  onFit?: (size: { cols: number; rows: number }) => void
  /** What may stand under the view for a while and take its height (a prompt's bar): the pane is fitted as if it were
   *  not there, or one there from the start would have the pane resized as it goes. */
  under?: RefObject<HTMLElement | null>
  /** Offered when lines are wider than the view and it is not fitting: turn fitting on. (While fitting, the same
   *  offer sends this view's size again.) */
  onFitRequest?: () => void
  /** The size `onFit` last gave is still on its way to the pane. */
  fitting?: boolean
  /** What shows is the screen as last seen, until the live one replaces it: marked as updating, and
   *  nothing is offered or measured from it (its width may be another size's). */
  stale?: boolean
}

const BOTTOM_SLACK = 24
/** A fitting view whose lines are still too wide this long after its last fit is not merely waiting for the agent to
 *  draw again: the pane has another size (another view's, or the fit failed). */
const FIT_SETTLES_MS = 1500
/** A change of this many rows or fewer (a bar shown over the view a moment: Live's) neither lays the
 *  lines out again nor resizes the pane (which has the agent repaint its whole screen): the view just stays
 *  at the bottom. A real change (the keyboard, the window) is more. */
/** Lines pushed off the top kept in place while the reader is scrolled up, at most. */
const KEPT_ABOVE = 2000
/**
 * The pane's output as selectable text in a natively scrolling scrollBox (pixel scrolling with momentum,
 * no tmux copy mode). Each snapshot is diffed line by line against what is shown: lines pushed off
 * the top or older lines added on top are removed/inserted, and the scroll position is corrected by
 * their height so the reader's place never jumps. At the bottom, the view follows new output.
 */
export function TerminalView({
  ansi,
  fontSize,
  onNeedMore,
  loadingMore,
  onFit,
  onFitRequest,
  under,
  fitting = false,
  stale = false,
}: Props) {
  const scroller = useRef<HTMLDivElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const probe = useRef<HTMLDivElement>(null)
  const dpr = useDevicePixelRatio() // rows in whole device pixels (`rowPx`)
  const wideProbe = useRef<HTMLDivElement>(null)
  const glyphProbe = useRef<HTMLSpanElement>(null)
  const emojiProbe = useRef<HTMLDivElement>(null)
  const shown = useRef<string[]>([])
  const above = useRef(0) // lines pushed off the top, still shown above `shown` while the reader is scrolled up
  /** This view gave the pane other columns (or was asked to fit it again): what was drawn for the old ones goes. */
  const refitted = useRef(false)
  const fittedCols = useRef(0) // the columns it last gave
  const atBottom = useRef(true)
  const [behind, setBehind] = useState(false)
  const [tooWide, setTooWide] = useState(false)
  const checkWide = () => {
    const scrollBox = scroller.current
    if (scrollBox) setTooWide(scrollBox.scrollWidth > scrollBox.clientWidth + 2)
  }
  const [settled, setSettled] = useState(false) // no fit since FIT_SETTLES_MS
  const settling = useRef<ReturnType<typeof setTimeout>>(undefined)
  const unsettle = () => {
    setSettled(false)
    clearTimeout(settling.current)
    settling.current = setTimeout(() => setSettled(true), FIT_SETTLES_MS)
  }
  const refit = useRef<() => void>(undefined)
  /** Takes the first `count` lines away; the height gone (negative), for the scroll position. */
  const removeTopLines = (count: number) => {
    const el = body.current
    let delta = 0
    for (let i = 0; i < count && el?.firstElementChild; i++) {
      delta -= (el.firstElementChild as HTMLElement).offsetHeight
      el.firstElementChild.remove()
    }
    return delta
  }
  const drawing = useRef(0) // when the screen now drawn arrived (`lib/diagnostics`: how long drawing takes)
  const [viewRows, setViewRows] = useState<number | undefined>(undefined) // measured while fitting
  const screens = useTerminalPrefs((s) => s.screens) // a fitted pane is this many views tall
  const lines = useMemo(() => {
    drawing.current = performance.now()
    // A pane taller than the view: its blank middle is shortened to fit (`collapseGap`), before aligning.
    const all = ansi === undefined ? null : ansiToLines(ansi.replace(/\n+$/, ''))
    return all && onFit && viewRows ? collapseGap(all, viewRows, Math.min(MAX_ROWS, viewRows * screens)) : all
  }, [ansi, viewRows, onFit, screens])

  useLayoutEffect(() => {
    const scrollBox = scroller.current
    const el = body.current
    if (!scrollBox || !el || !lines) return
    const prev = shown.current
    const { removeTop, insertTop } = align(prev, lines)
    let delta = 0

    // Lines pushed off the top: gone at once at the bottom. Scrolled up, they stay where they are, so the
    // reader's place does not move and nothing writes the scroll position mid-gesture (which stops a
    // trackpad's or a phone's momentum); they go once the reader is back at the bottom.
    // None are kept while a fit to other columns settles: they are the old ones' lines, which the pane never draws again.
    if (settled && !fitting) refitted.current = false
    const keep = !atBottom.current && insertTop === 0 && above.current + removeTop <= KEPT_ABOVE && !refitted.current
    if (keep) above.current += removeTop
    else {
      delta += removeTopLines(above.current + removeTop)
      above.current = 0
    }
    const top = above.current // children before the lines of `lines`
    const inserted: HTMLElement[] = []
    for (let i = insertTop - 1; i >= 0; i--) {
      const div = document.createElement('div')
      div.innerHTML = lines[i]
      el.prepend(div)
      inserted.push(div)
    }
    for (const div of inserted) delta += div.offsetHeight

    // What the DOM now holds, line for line, versus what it should hold.
    const current = [...lines.slice(0, insertTop), ...prev.slice(removeTop)]
    const children = el.children
    let changedBelow = removeTop > 0
    for (let i = insertTop; i < lines.length; i++) {
      if (top + i < children.length) {
        if (current[i] !== lines[i]) {
          children[top + i].innerHTML = lines[i]
          changedBelow = true
        }
      } else {
        const div = document.createElement('div')
        div.innerHTML = lines[i]
        el.append(div)
        changedBelow = true
      }
    }
    while (children.length > top + lines.length) {
      el.lastElementChild!.remove()
      changedBelow = true
    }
    shown.current = lines

    checkWide()
    if (atBottom.current) scrollBox.scrollTop = scrollBox.scrollHeight
    else {
      if (delta) scrollBox.scrollTop += delta // only a real correction: a write mid-gesture stops its momentum
      if (changedBelow) setBehind(true)
    }
  }, [lines])

  // Fit: how many cells across and lines down this scrollBox shows at the current font size, measured again
  // when the scrollBox resizes or fonts arrive. The probe is one line of ten cells in the same font and line
  // height as the output (whose non-ASCII text is boxed to its cells, see lib/ansi.ts).
  useLayoutEffect(() => {
    if (lines) countRender(performance.now() - drawing.current) // after the one above has drawn it
  }, [lines])

  useEffect(() => {
    const scrollBox = scroller.current
    if (!scrollBox || !onFit) return
    let timer: ReturnType<typeof setTimeout> | undefined
    let guard = new FitGuard() // never the same size twice, never bouncing between two
    const stable = new StableHeight() // what comes and goes around the view never resizes the pane
    const touch = window.matchMedia?.(TOUCH_QUERY).matches ?? false
    let change: FrameChange | undefined // a deliberate frame change since the last fit (`watchFrame`)
    let measured = -1 // the width last measured
    let asked = false // the reader asked for the next fit
    let epoch = 0 // full screens entered and left: a new frame for StableHeight
    const measure = () => {
      // At the bottom, it stays there through the change at once (not a moment later, its last lines hidden).
      if (atBottom.current) scrollBox.scrollTop = scrollBox.scrollHeight
      setWideScale(scrollBox, probe.current, wideProbe.current)
      setEmojiScale(scrollBox, probe.current, emojiProbe.current)
      checkWide() // a view made wider may show its lines whole, though the pane, and so its screen, stays as it is
      if (scrollBox.clientWidth !== measured) unsettle() // resized or rotated: wider lines are to be expected for now
      measured = scrollBox.clientWidth
      clearTimeout(timer)
      timer = setTimeout(() => {
        if (paneDrag.getState()) return
        const line = probe.current!.getBoundingClientRect()
        const style = getComputedStyle(scrollBox)
        const width = scrollBox.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
        const height = scrollBox.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom)
        const cols = Math.max(20, Math.floor((width - 1) / (line.width / 10)))
        const taken = under?.current?.offsetHeight ?? 0
        const fitted = stable.height(frameOf(Math.round(width), touch, window, epoch), height + taken)
        const rows = Math.min(200, Math.max(5, Math.floor(fitted / line.height)))
        const cause = change ? 'frame' : 'content'
        const why = change
        change = undefined
        if (!guard.allow({ cols, rows }, Date.now(), cause)) return
        console.info('[terminal]', fitLine({ cols, rows }, cause, why))
        if (asked || cols !== fittedCols.current) {
          // At once, not at the next draw: a pane that has this size already draws nothing.
          refitted.current = true
          const delta = removeTopLines(above.current)
          above.current = 0
          if (delta) scrollBox.scrollTop += delta
          checkWide()
        }
        asked = false
        fittedCols.current = cols
        setViewRows(rows)
        unsettle()
        onFit({ cols, rows })
      }, 250)
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(scrollBox)
    const stopFonts = onFontsLoaded(measure)
    // The frame changed on purpose: fit once it settles (the debounce above), never taken for a bounce.
    const stopDrag = paneDrag.subscribe((active) => {
      if (!active) measure()
    })
    const unwatch = watchFrame((c) => {
      if (c === 'fullscreen') epoch++
      change = c
      measure()
    })
    refit.current = () => {
      guard = new FitGuard() // asked for: this size is sent though it was before
      asked = true
      unsettle()
      measure()
    }
    return () => {
      refit.current = undefined
      clearTimeout(timer)
      clearTimeout(settling.current)
      stopDrag()
      unwatch()
      observer.disconnect()
      stopFonts()
    }
  }, [onFit, fontSize, under])

  // A fit that took long to arrive: the agent draws again only now.
  useEffect(() => {
    if (onFit && !fitting) unsettle()
  }, [onFit, fitting])

  // Wider than the view (offered a refit): checked as lines are drawn, and again when the web font arrives, which
  // widens the lines and not the box. A fitting view offers it once settled, and never refits by itself: two views
  // of one session would keep resizing its pane under each other.
  useEffect(() => onFontsLoaded(checkWide), [])
  const offersFit = tooWide && !stale && (onFit ? settled && !fitting : onFitRequest !== undefined)

  const onScroll = () => {
    const scrollBox = scroller.current!
    atBottom.current = scrollBox.scrollHeight - scrollBox.scrollTop - scrollBox.clientHeight < BOTTOM_SLACK
    if (atBottom.current) setBehind(false)
    if (scrollBox.scrollTop < scrollBox.clientHeight && onNeedMore && !loadingMore) onNeedMore()
  }

  return (
    <div className={`${look.terminal} relative flex min-h-0 flex-1 flex-col overflow-hidden`}>
      {loadingMore ? (
        <p className={`${look.terminalNote} absolute inset-x-0 top-0 z-10 flex items-center justify-center gap-2 py-1`}>
          <Spinner className="size-3" /> Loading older output…
        </p>
      ) : null}
      <div
        ref={scroller}
        onScroll={onScroll}
        className="min-h-0 flex-1 overflow-auto overscroll-y-contain [scrollbar-gutter:stable] p-2 font-mono whitespace-pre text-terminal-fg [-webkit-text-size-adjust:none] [overflow-anchor:none] [text-size-adjust:none] [&>div>div]:relative [&>div>div]:isolate [&>div>div]:min-h-[1lh]"
        style={{ fontSize, lineHeight: `${rowPx(fontSize, dpr)}px` }}
        role="log"
        aria-label="Session output"
        data-component="terminal"
        data-bounded // its scrollback is kept to a bound (diagnostics measure growth without it)
        tabIndex={0}
        data-own-keys // the app's own key shortcuts (the chip row's [ ]) leave it alone
      >
        <div ref={probe} aria-hidden className="pointer-events-none invisible absolute w-max">
          {/* An inline run: its height is the glyphs' own (ascent to descent), the row's is the div's. */}
          <span ref={glyphProbe}>MMMMMMMMMM</span>
        </div>
        {/* Ten CJK characters as the fallback font draws them unscaled: how much to scale them to two cells. */}
        <div ref={wideProbe} aria-hidden className="pointer-events-none invisible absolute w-max">
          中文汉字测试终端宽度
        </div>
        <div ref={emojiProbe} aria-hidden className="pointer-events-none invisible absolute w-max">
          💗💗💗💗💗💗💗💗💗💗
        </div>
        {/* One div per line, written by the effect above. */}
        <div ref={body} data-lines />
      </div>
      {stale ? (
        <Badge className="pointer-events-none absolute top-2 right-3" aria-live="polite">
          Updating…
        </Badge>
      ) : null}
      {offersFit ? (
        <Button
          size="sm"
          variant="secondary"
          floating
          className="absolute top-2 right-3"
          onClick={() => (onFit ? refit.current?.() : onFitRequest?.())}
        >
          <MoveHorizontal /> Fit width
        </Button>
      ) : null}
      {behind ? (
        <Button
          size="sm"
          variant="secondary"
          floating
          className="absolute right-3 bottom-3"
          onClick={() => {
            const scrollBox = scroller.current!
            scrollBox.scrollTop = scrollBox.scrollHeight
            atBottom.current = true
            setBehind(false)
          }}
        >
          <ArrowDown /> New output
        </Button>
      ) : null}
    </div>
  )
}

/** How much a CJK glyph is scaled to be exactly two cells wide in this browser (`term-wide`, tokens.css):
 *  two of the monospace font's cells over the fallback font's own width, measured on ten of each. */
function setWideScale(box: HTMLElement, cells: HTMLElement | null, wide: HTMLElement | null) {
  const cell = (cells?.getBoundingClientRect().width ?? 0) / 10
  const glyph = (wide?.getBoundingClientRect().width ?? 0) / 10
  if (cell > 0 && glyph > 0) box.style.setProperty('--wide-scale', String((2 * cell) / glyph))
}

/** How much an emoji is scaled to fit its two cells (`term-emoji`, tokens.css): two cells over the colour
 *  emoji font's width, when that is wider; never larger than it is drawn. */
function setEmojiScale(box: HTMLElement, cells: HTMLElement | null, emoji: HTMLElement | null) {
  const cell = (cells?.getBoundingClientRect().width ?? 0) / 10
  const glyph = (emoji?.getBoundingClientRect().width ?? 0) / 10
  if (cell > 0 && glyph > 0) box.style.setProperty('--emoji-scale', String(Math.min(1, (2 * cell) / glyph)))
}
