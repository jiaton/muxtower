import type { ComponentProps, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { HeaderZone, headerTitleInset } from './header-grid'

/** A column of the app: a fixed header and a body that scrolls on its own. */
/** A pane of the layout; `ruled`: a rule along its side, against the pane beside it. */
export function Pane({ className, ruled = false, ...props }: ComponentProps<'section'> & { ruled?: boolean }) {
  return <section className={cn('flex min-h-0 min-w-0 flex-col bg-bg', ruled && 'border-r border-border', className)} {...props} />
}

/** A header's two sizes. `compact`: 52 px and its rule, as high as a finger's 40 px button needs and no more; its two
 *  lines on 20 and 16 px, and a group of buttons no taller for its own edge. Its second line cuts its own words
 *  (`MetaLine`): cut here, a control on it would lose what of it is taller than the line. */
const SIZE = {
  normal: { rows: 'pt-2 pb-2', title: '', subtitle: 'truncate', actions: '' },
  compact: { rows: 'pt-1.5 pb-1.5', title: 'leading-5', subtitle: 'leading-4', actions: '-my-1' },
}

/** The top bar of a pane: optional leading control (back), title with a subtitle, trailing actions. The
 *  controls never give way: the title has what room is left. `zone`: the
 *  control that shows the panes the layout hides, in the header grid's lead zone (`header-grid.tsx`), ruled
 *  off for the header's full height, the title on the grid's title edge after it. */
export function PaneHeader({
  zone,
  leading,
  title,
  subtitle,
  actions,
  children,
  className,
  component,
  size = 'normal',
  swipes,
}: {
  /** The area's name for diagnostics (`data-component`: where a slow tap landed), a fixed phrase. */
  component?: string
  size?: keyof typeof SIZE
  /** Drawn sideways by a finger, it goes to the tab beside (`TitleSwipe`). */
  swipes?: boolean
  zone?: ReactNode
  leading?: ReactNode
  title: ReactNode
  subtitle?: ReactNode
  actions?: ReactNode
  /** Extra rows under the title row (search, filters). */
  children?: ReactNode
  className?: string
}) {
  const sized = SIZE[size]
  const rows = (
    <>
      <div className="flex min-h-10 items-center gap-1.5">
        {leading}
        <div data-title-block className="min-w-0 flex-1">
          <div className={cn('flex min-w-0 items-center gap-2 text-base font-semibold', sized.title)}>{title}</div>
          {subtitle ? <div className={cn('text-xs text-fg-muted', sized.subtitle)}>{subtitle}</div> : null}
        </div>
        {actions ? <div className={cn('flex shrink-0 items-center gap-0.5', sized.actions)}>{actions}</div> : null}
      </div>
      {children}
    </>
  )
  return zone ? (
    <header
      data-component={component}
      data-title-swipe={swipes ? '' : undefined}
      className={cn('flex shrink-0 border-b border-border bg-bg', className)}
    >
      <HeaderZone>{zone}</HeaderZone>
      <div className={cn('flex min-w-0 flex-1 flex-col gap-2 pr-3 sm:pr-4', sized.rows, headerTitleInset)}>{rows}</div>
    </header>
  ) : (
    <header
      data-component={component}
      data-title-swipe={swipes ? '' : undefined}
      className={cn('flex shrink-0 flex-col gap-2 border-b border-border bg-bg px-3 sm:px-4', sized.rows, className)}
    >
      {rows}
    </header>
  )
}

/** A title's words by themselves, as a compact header's first line has them (`height` high): one passing over it. */
export function PassingTitle({ height, children, ...props }: Omit<ComponentProps<'span'>, 'className' | 'style'> & { height: number }) {
  return (
    <span
      className="absolute inset-x-0 top-0 flex items-center text-base leading-5 font-semibold will-change-transform"
      style={{ height }}
      {...props}
    >
      <span className="truncate">{children}</span>
    </span>
  )
}

/** The scrolling part of a pane. */
export function PaneBody({ className, ...props }: ComponentProps<'div'>) {
  // The last thing on the page (no tab bar under it): clear of a phone's home indicator.
  return <div className={cn('min-h-0 flex-1 overflow-y-auto overscroll-contain pb-[env(safe-area-inset-bottom)]', className)} {...props} />
}
