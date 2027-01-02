import type { ReactNode } from 'react'
import { Button, type ButtonProps } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import { cn } from '@/lib/cn'
import { PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'

/** What the clock is hit by under a finger: 40 px high and at least as wide, all within the title bar. On a
 *  phone it stands on the bar's first line, so most of it is below; else on the second, so above, as the ⓘ's. */
const HIT =
  'relative pointer-coarse:after:absolute pointer-coarse:after:left-1/2 pointer-coarse:after:w-full pointer-coarse:after:min-w-10 pointer-coarse:after:-translate-x-1/2'
const HIT_FIRST_LINE = 'h-5 pointer-coarse:after:-top-1.5 pointer-coarse:after:-bottom-3.5'
const HIT_SECOND_LINE = 'h-6 pointer-coarse:after:-top-4 pointer-coarse:after:bottom-0'

/** The clock in a session's header: when its next trigger runs (`children`, as short as it can be said),
 *  `label` saying it whole, `icon` the sign of what sets that one off. A button, for a `Popover`'s trigger. */
export function HeaderClock({ label, icon, children, className, ...props }: ButtonProps & { label: string; icon: ReactNode }) {
  const phone = useMediaQuery(PHONE_QUERY)
  return (
    <Button
      variant="plain"
      aria-label={label}
      title={label}
      data-swipe-too
      className={cn('flex shrink-0 items-center gap-1', ink.meta, HIT, phone ? HIT_FIRST_LINE : HIT_SECOND_LINE, className)}
      {...props}
    >
      {icon}
      {children}
    </Button>
  )
}
