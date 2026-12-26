import { Slot } from '@radix-ui/react-slot'
import type { ReactElement, ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { Button } from './button'
import { Chevron } from './indicators'
import { listItem } from './intents'
import { box, text, textRole } from './styles'

/**
 * A list's row in one line: marks, a name, what the row holds (`LineToggle`), a note at the end. The whole line is the
 * link's target, but for those buttons. Not `listRow`: that one is a card of three lines with an avatar. In a `group`,
 * whose menu a mouse finds in the note's place.
 */
export function ListLine({
  marks,
  link,
  strong,
  children,
  note,
  second,
  under,
  nested,
  dim,
}: {
  marks: ReactNode
  /** The link, its name in it: the name gives way last, cut short where there is no room. */
  link: ReactElement
  /** The name stands out: unread, or it needs you. */
  strong?: boolean
  /** The buttons. */
  children?: ReactNode
  note?: string
  /** A second line under the name: what it asks. */
  second?: string
  /** What is open under the line. */
  under?: ReactNode
  /** It has a mark more in front. */
  nested?: boolean
  /** Out of reach just now. */
  dim?: boolean
}) {
  return (
    <div data-one-line className={cn(listItem({ dim }), box({ hover: 'muted' }), 'relative')}>
      <div className="flex min-h-8 min-w-0 items-center gap-2 px-3 sm:px-4 pointer-coarse:min-h-10">
        {marks}
        {/* The link's own box is its name; its `after` covers the line. */}
        <Slot
          className={cn(
            text({ size: 'sm', weight: strong ? 'semibold' : undefined }),
            'min-w-0 flex-1 truncate outline-none after:absolute after:inset-0 focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-focus',
          )}
        >
          {link}
        </Slot>
        {children}
        {/* Last, so that the notes line up. */}
        {note ? (
          <span
            data-line-note
            title={note}
            className={cn(
              textRole.meta,
              'shrink-0 truncate pointer-fine:group-focus-within:opacity-0 pointer-fine:group-hover:opacity-0',
              children ? 'max-w-16' : 'max-w-24',
            )}
          >
            {note}
          </span>
        ) : null}
      </div>
      {second ? (
        <p
          data-asks
          className={cn(
            text({ size: 'sm', tone: 'warning', weight: 'medium' }),
            '-mt-1 truncate pr-3 pb-1.5 sm:pr-4',
            nested ? 'pl-[3.625rem] sm:pl-[3.875rem]' : 'pl-9 sm:pl-10',
          )}
        >
          {second}
        </p>
      ) : null}
      {under ? <div className="relative z-10 pr-3 pb-1.5 pl-9 sm:pr-4 sm:pl-10">{under}</div> : null}
    </div>
  )
}

/** The button on a line for what its row holds: an icon, how many, whether they show. Not `RowToggle`: that one is a line
 *  of its own, in words; here `label` says them. Without `onToggle` it cannot be folded (something in there needs you). */
export function LineToggle({
  icon,
  count,
  label,
  unread,
  open,
  onToggle,
}: {
  icon: ReactNode
  count: number
  label: string
  /** Something in there is unread. */
  unread?: boolean
  open: boolean
  onToggle?: () => void
}) {
  return (
    <Button
      variant="ghost"
      size="xs"
      tone={unread && !open ? 'accent' : 'muted'}
      aria-label={label}
      title={label}
      disabled={!onToggle}
      onClick={onToggle}
      className="relative z-10 gap-0.5 px-1 pointer-coarse:h-10 pointer-coarse:min-w-10 [&_svg]:size-3.5"
    >
      {icon}
      {count}
      <Chevron open={open} />
    </Button>
  )
}
