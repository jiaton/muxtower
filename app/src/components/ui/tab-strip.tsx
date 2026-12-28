import { Slot, Slottable } from '@radix-ui/react-slot'
import { X } from 'lucide-react'
import type { ComponentProps, CSSProperties, DragEvent, KeyboardEvent, MouseEvent, ReactElement, ReactNode, Ref } from 'react'
import { cn } from '@/lib/cn'
import { ScrollRow } from './scroll-row'
import { Skeleton } from './skeleton'

/** The strip has the ground of the title bar under it (`PaneHeader`), and so has every tab but the open one. */
const strip = 'shrink-0 border-b border-border bg-bg'
/** What a tab lies on, and what the fade before its × ends in: `open`, the lifted one's too. Under the mouse a step between
 *  the strip's ground and the open tab's where it is dark, away from the open tab's where it is light: never to be taken for
 *  the open one. Opaque, as the fade covers the name. */
const ground = {
  open: '[--tab-ground:var(--color-surface)]',
  other: '[--tab-ground:var(--color-bg)] hover:[--tab-ground:color-mix(in_oklab,var(--color-border)_15%,var(--color-bg))]',
}
/** A tab's height to the eye. */
const height = 'h-9'
/** For a finger 6 px more, unseen, over the edge of the header below, where nothing is (`e2e/foldable.spec.ts`): 42 px. */
const reach = {
  strip: 'pointer-coarse:relative pointer-coarse:z-10',
  row: 'pointer-coarse:-mb-1.5 pointer-coarse:pb-1.5',
  tab: "pointer-coarse:after:absolute pointer-coarse:after:inset-x-0 pointer-coarse:after:top-full pointer-coarse:after:h-1.5 pointer-coarse:after:content-['']",
}

/**
 * A horizontal strip of tabs at the top of a pane: tabs shrink to fit the available width down to a minimum
 * (`min-w-28`; the open one more, for its ×, and one with a `detail`), and fall back to sideways scrolling
 * (`ScrollRow`) only once the bar is full beyond that floor.
 */
export function TabStrip({
  label,
  component,
  scrollRef,
  children,
}: {
  label: string
  /** Fixed name for diagnostics (`data-component`). */
  component?: string
  scrollRef?: Ref<HTMLDivElement>
  children: ReactNode
}) {
  return (
    <nav aria-label={label} data-component={component} data-own-swipe data-keeps-drawer className={cn(strip, reach.strip)}>
      <ScrollRow ref={scrollRef} className={cn('items-stretch', reach.row)}>
        {children}
      </ScrollRow>
    </nav>
  )
}

/** The strip while its tabs are not known yet: as high as it will be, so that nothing under it moves when they come. */
export function TabStripSkeleton({ tabs }: { tabs: number }) {
  return (
    <div aria-hidden data-component="session tabs loading" className={cn(strip, 'flex overflow-hidden')}>
      {Array.from({ length: Math.max(1, tabs) }, (_, i) => (
        <div key={i} className={cn('flex max-w-52 min-w-28 flex-1 basis-0 flex-col justify-center border-r border-border px-2', height)}>
          <Skeleton className="w-3/4" />
        </div>
      ))}
    </div>
  )
}

export interface TabStripItemProps {
  /** Outer wrapper ref (e.g. dnd-kit `setNodeRef`). */
  ref?: Ref<HTMLDivElement>
  /** Router `<Link>` element for the tab's primary target; omitted in drag overlays. */
  link?: ReactElement
  icon?: ReactNode
  label: string
  /** Where it belongs, for its title and a screen reader. */
  place: string
  /** Said after the name where the name alone does not tell it from another tab: never cut away for it. */
  detail?: string
  active?: boolean
  /** Highlighted when the tab has unread activity or needs attention. */
  emphasis?: boolean
  /** Quieter when the session is offline. */
  dim?: boolean
  /** Left faint in its slot while being dragged. */
  dragging?: boolean
  /** Drawn inside a `DragOverlay`: lifted with a shadow and grabbing cursor. */
  lifted?: boolean
  /** The × takes the tab away; `byKeyboard`: pressed with a key. */
  onRemove?: (byKeyboard: boolean) => void
  removeLabel?: string
  /** Drag attributes and listeners spread onto the tab's primary trigger (not the ×). */
  dragProps?: Record<string, unknown>
  style?: CSSProperties
  'data-tab-id'?: string
}

/**
 * One tab in a `TabStrip`: a status icon, its name and an ×. The open tab is a step lighter than the strip, with an accent
 * underline; the others have the strip's ground, and a small step under the mouse. Under a finger there is no ×: a
 * second tap on a tab just chosen would hit it. Nothing here fades: a fade that a switch starts has the strip styled
 * and painted again at each frame (with 30 tabs, all that opening a long conversation sets off: 152 ms with it, 116 without).
 */
export function TabStripItem({
  ref,
  link,
  icon,
  label,
  place,
  detail,
  active = false,
  emphasis = false,
  dim = false,
  dragging = false,
  lifted = false,
  onRemove,
  removeLabel,
  dragProps,
  style,
  'data-tab-id': tabId,
}: TabStripItemProps) {
  const title = `${label}, ${place}`
  const triggerClass = cn(
    'flex h-full min-w-0 flex-1 items-center gap-1.5 pl-2 text-left text-xs select-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus',
    reach.tab,
    !lifted && active ? 'pr-6 pointer-coarse:pr-2' : 'pr-2',
  )

  const {
    onMouseDown: dragMouseDown,
    onTouchStart: dragTouchStart,
    onKeyDown: dragKeyDown,
    tabIndex: _dragTabIndex,
    ...dragAttrs
  } = (dragProps ?? {}) as {
    onMouseDown?: (e: MouseEvent) => void
    onTouchStart?: (e: unknown) => void
    onKeyDown?: (e: KeyboardEvent) => void
    tabIndex?: number
    [key: string]: unknown
  }

  const triggerProps: ComponentProps<'button'> & Record<string, unknown> = {
    ...dragAttrs,
    draggable: false,
    title,
    'aria-current': active ? 'page' : undefined,
    onDragStart: (e: DragEvent) => e.preventDefault(),
    onKeyDown: dragKeyDown,
    className: triggerClass,
  }

  const content = (
    <>
      {icon ? <span className="inline-flex shrink-0 items-center">{icon}</span> : null}
      <span className={cn('min-w-0 truncate', emphasis ? 'font-semibold text-fg' : active && 'font-medium text-fg')}>{label}</span>
      {detail ? (
        <span aria-hidden className="-ml-1.5 max-w-2/3 shrink-0 truncate whitespace-pre text-fg-muted">
          {` · ${detail}`}
        </span>
      ) : null}
      <span className="sr-only">, {place}</span>
    </>
  )

  return (
    <div
      ref={ref}
      style={style}
      data-tab-id={tabId}
      data-tab-active={active ? 'true' : undefined}
      onMouseDown={(e) => e.button === 0 && dragMouseDown?.(e)} // the other buttons are the browser's
      onTouchStart={dragTouchStart as ComponentProps<'div'>['onTouchStart']}
      className={cn(
        'group/tab relative flex items-center [-webkit-touch-callout:none]',
        height,
        'bg-(--tab-ground)',
        lifted || active ? ground.open : ground.other,
        lifted
          ? 'max-w-52 min-w-28 shrink-0 cursor-grabbing rounded-md border border-border text-fg shadow-card'
          : cn(
              'flex-1 basis-0 border-r border-border',
              detail ? (active ? 'min-w-40' : 'min-w-36') : active ? 'min-w-32' : 'min-w-28',
              active
                ? "max-w-64 text-fg after:pointer-events-none after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-accent after:content-['']"
                : 'max-w-52 text-fg-muted hover:text-fg',
            ),
        dim && 'opacity-60',
        dragging && 'opacity-30',
      )}
    >
      {link ? (
        <Slot {...triggerProps}>
          <Slottable>{link}</Slottable>
          {content}
        </Slot>
      ) : (
        <div className={triggerClass}>{content}</div>
      )}
      {onRemove ? (
        <div
          className={cn(
            'pointer-events-none absolute inset-y-0 right-0 flex items-center pr-1 pointer-coarse:hidden',
            !active &&
              'group-focus-within/tab:bg-gradient-to-l group-focus-within/tab:from-(--tab-ground) group-focus-within/tab:from-75% group-focus-within/tab:to-transparent group-focus-within/tab:pl-2 group-hover/tab:bg-gradient-to-l group-hover/tab:from-(--tab-ground) group-hover/tab:from-75% group-hover/tab:to-transparent group-hover/tab:pl-2',
          )}
        >
          <button
            type="button"
            aria-label={removeLabel}
            title={removeLabel}
            onMouseDown={(e) => e.stopPropagation()}
            onTouchStart={(e) => e.stopPropagation()}
            onClick={(e) => onRemove(e.detail === 0)}
            className={cn(
              'flex h-5 shrink-0 items-center justify-center rounded-sm text-fg-muted hover:bg-surface-muted hover:text-fg focus-visible:pointer-events-auto focus-visible:w-5 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-focus',
              active
                ? 'pointer-events-auto w-5 opacity-70 hover:opacity-100'
                : 'pointer-events-none w-0 overflow-hidden opacity-0 group-focus-within/tab:pointer-events-auto group-focus-within/tab:w-5 group-focus-within/tab:opacity-70 group-hover/tab:pointer-events-auto group-hover/tab:w-5 group-hover/tab:opacity-70 hover:opacity-100',
            )}
          >
            <X aria-hidden className="size-3.5" />
          </button>
        </div>
      ) : null}
    </div>
  )
}
