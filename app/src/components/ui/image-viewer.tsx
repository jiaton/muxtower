import { ChevronLeft, ChevronRight, Download } from 'lucide-react'
import { useEffectEvent, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { Button } from './button'
import { Dialog, DialogContent } from './dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from './dropdown-menu'
import type { Point } from './image-pinch'
import { imageFile, saveImage } from './image-save'
import { bindStage } from './image-stage'
import { ink } from './intents'

/** The picture a finger was held on: which one, where in the viewer, and its file (undefined while it is read, null when
 *  it cannot be). */
interface Save {
  index: number
  image: HTMLImageElement
  at: Point
  file?: File | null
}

function Stage({
  go,
  onHold,
  children,
}: {
  go: (by: number) => void
  onHold: (image: HTMLImageElement, at: Point) => void
  children: ReactNode
}) {
  const stage = useRef<HTMLDivElement>(null)
  const swipe = useEffectEvent(go)
  const hold = useEffectEvent(onHold)
  useLayoutEffect(() => bindStage(stage.current!, swipe, hold), [])

  return (
    <div
      ref={stage}
      data-testid="image-stage"
      className="flex size-full touch-pan-y touch-pinch-zoom items-center justify-center overflow-hidden select-none has-[img]:touch-none"
    >
      <div className="flex size-full items-center justify-center [&_img]:max-h-full [&_img]:max-w-full [&_img]:object-contain [&_img]:[-webkit-touch-callout:none] [&_video]:max-h-full">
        {children}
      </div>
    </div>
  )
}

/**
 * Pictures and videos shown large, one at a time, in a dialog: `count` of them, `index` the one shown, each
 * drawn by `slide(i)` (an <img>, or a `VideoPlayer`). ←/→ (and the arrows on screen with a mouse) or a swipe
 * go to the previous or next, "3 / 7" says where; a mouse wheel, two-finger pinch, trackpad pinch, or double tap (or
 * double click) zooms a picture in, and the zoomed picture follows a drag; a finger held still on it offers to
 * save it; Esc or a tap outside closes. A video is the browser's own player: a tap on it is the player's
 * (never captured, never a zoom), a drag along its controls scrubs rather than swipes, and it pauses when
 * the viewer moves on or closes. Its pointer events stay in it: a swipe here never turns the page's views
 * or goes back.
 */
export function ImageViewer({
  count,
  index,
  onIndexChange,
  onClose,
  title,
  description,
  slide,
}: {
  count: number
  index: number | null // null: closed
  onIndexChange: (index: number) => void
  onClose: () => void
  title: (index: number) => string
  description?: (index: number) => ReactNode
  slide: (index: number) => ReactNode
}) {
  const open = index !== null && count > 0
  const at = Math.min(Math.max(index ?? 0, 0), Math.max(count - 1, 0))
  const frame = useRef<HTMLDivElement>(null)
  const [save, setSave] = useState<Save | null>(null)
  const pause = () => frame.current?.querySelector('video')?.pause()
  const go = (by: number) => {
    const next = at + by
    if (next < 0 || next >= count) return
    pause()
    setSave(null)
    onIndexChange(next)
  }

  const hold = (image: HTMLImageElement, { x, y }: Point) => {
    navigator.vibrate?.(10)
    const box = frame.current!.getBoundingClientRect()
    setSave({ index: at, image, at: { x: x - box.left, y: y - box.top } })
    void imageFile(image, title(at)).then((file) => setSave((now) => (now?.image === image ? { ...now, file } : now)))
  }

  return (
    <Dialog open={open} onOpenChange={(o) => (o ? undefined : (pause(), setSave(null), onClose()))}>
      {open ? (
        <DialogContent
          title={title(at)}
          description={description?.(at)}
          className="sm:max-w-5xl"
          onKeyDown={(e) => {
            if (save?.index === at) return // the menu's keys, not the viewer's
            if (e.defaultPrevented || e.target instanceof HTMLVideoElement || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
            if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return
            e.preventDefault()
            go(e.key === 'ArrowRight' ? 1 : -1)
          }}
        >
          <div ref={frame} className="relative flex h-[70dvh] min-h-0 shrink items-center justify-center">
            <Stage key={at} go={go} onHold={hold}>
              {slide(at)}
            </Stage>
            {save?.index === at ? <SaveMenu save={save} viewer={frame} onClose={() => setSave(null)} /> : null}
            {count > 1 ? (
              <>
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label="Previous"
                  disabled={at === 0}
                  onClick={() => go(-1)}
                  className="absolute left-1 hidden pointer-fine:inline-flex"
                >
                  <ChevronLeft />
                </Button>
                <Button
                  variant="secondary"
                  size="icon"
                  aria-label="Next"
                  disabled={at === count - 1}
                  onClick={() => go(1)}
                  className="absolute right-1 hidden pointer-fine:inline-flex"
                >
                  <ChevronRight />
                </Button>
              </>
            ) : null}
          </div>
          {count > 1 ? (
            <p className={`${ink.meta} ${ink.count} text-center`} aria-live="polite">
              {at + 1} / {count}
            </p>
          ) : null}
        </DialogContent>
      ) : null}
    </Dialog>
  )
}

/** What a hold on a picture opens, where the finger is (a sheet on a phone). Modal, so a tap outside or Esc closes it
 *  alone, not the viewer. */
function SaveMenu({ save: { at, file }, viewer, onClose }: { save: Save; viewer: RefObject<HTMLElement | null>; onClose: () => void }) {
  return (
    <DropdownMenu modal open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DropdownMenuTrigger
        aria-label="Picture actions"
        tabIndex={-1}
        className="pointer-events-none absolute size-0"
        style={{ left: at.x, top: at.y }}
      />
      <DropdownMenuContent
        align="start"
        onCloseAutoFocus={(e) => {
          e.preventDefault()
          viewer.current?.closest<HTMLElement>('[role="dialog"]')?.focus()
        }}
      >
        <DropdownMenuItem icon={Download} disabled={!file} onSelect={() => (file ? void saveImage(file) : undefined)}>
          {file === null ? 'This picture can’t be saved' : 'Save image'}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
