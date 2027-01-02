import * as DialogPrimitive from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { useEffect, useRef, useState, type ComponentProps, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { TALL_PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { BackLayer } from './back-stack'

export const Dialog = DialogPrimitive.Root
export const DialogTrigger = DialogPrimitive.Trigger
export const DialogClose = DialogPrimitive.Close

/** Whether Esc is for a popup inside the dialog rather than the dialog: it comes from a field whose list is
 *  open (a suggestion list, the mention menu: `aria-expanded`). That field closes its list; the next Esc
 *  closes the dialog. (The dialog hears Esc first, before the field: it listens on the page, capturing.) */
export const escapeForPopup = (target: EventTarget | null) =>
  target instanceof Element && target.matches('input, textarea, [role="combobox"]') && target.getAttribute('aria-expanded') === 'true'

// The last control focused outside menus and dialogs: where focus goes back to when a dialog opened from a
// menu closes (the menu item that opened it is gone, and the page itself would get focus otherwise).
let lastOutside: HTMLElement | null = null
if (typeof document !== 'undefined')
  document.addEventListener(
    'focusin',
    (e) => {
      const t = e.target
      if (t instanceof HTMLElement && t.tabIndex >= 0 && !t.closest('[role="menu"], [role="dialog"]')) lastOutside = t
    },
    true,
  )

/** Where focus goes back to when a dialog opening now closes: what had it, else (opened from a menu) the
 *  control the menu was opened from. */
export function returnTarget(): HTMLElement | null {
  const now = document.activeElement
  const usable = now instanceof HTMLElement && now !== document.body && !now.closest('[role="menu"]') && now.tabIndex >= 0
  return usable ? null : lastOutside // null: Radix's own (what had focus) is right
}

/** Bottom sheet on phones, centered dialog from `sm` up. Esc closes it, its edits dropped (a dialog keeps
 *  nothing it was not told to save), except while a list inside it is open: then only the list. Back closes
 *  it too (`back`), keeping the page under it. */
export function DialogContent({
  className,
  title,
  description,
  children,
  onEscapeKeyDown,
  onCloseAutoFocus,
  titleIcon,
  actions,
  fill = false,
  back = true,
  ...props
}: ComponentProps<typeof DialogPrimitive.Content> & {
  /** Back closes it (a layer of the back stack). False only for a dialog that is a page of its own, which
   *  Back leaves as it leaves any page (the phone's Todo sheet). */
  back?: boolean
  /** A list that runs edge to edge under the title (rows ruled across): no side padding around it, the list
   *  scrolling on its own, the sheet tall on a phone. `padded`: a text to read instead, in line with the title. */
  fill?: boolean | 'padded'
  title: string
  description?: ReactNode
  /** Stands before the title (a project's colour dot). */
  titleIcon?: ReactNode
  /** On the title's line, before the close button (a `Button`: New). */
  actions?: ReactNode
}) {
  const [returnTo] = useState(returnTarget)
  const closer = useRef<HTMLButtonElement>(null)
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-[80] bg-overlay" />
      <DialogPrimitive.Content
        className={cn(
          'fixed inset-x-0 bottom-0 z-[80] flex max-h-[90dvh] flex-col gap-4 overflow-y-auto rounded-t-lg border border-border bg-surface p-5 pb-[max(1.25rem,env(safe-area-inset-bottom))] shadow-card',
          'sm:inset-auto sm:top-1/2 sm:left-1/2 sm:w-full sm:max-w-md sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-lg',
          'has-data-dialog-foot:scroll-pb-28', // what is tabbed to does not come to rest under a foot
          fill && 'h-[85dvh] gap-2 overflow-hidden px-0 pb-0 sm:h-auto sm:max-h-[80dvh]',
          className,
        )}
        onEscapeKeyDown={(e) => {
          onEscapeKeyDown?.(e)
          if (escapeForPopup(e.target)) e.preventDefault()
        }}
        onCloseAutoFocus={(e) => {
          onCloseAutoFocus?.(e)
          if (e.defaultPrevented || !returnTo?.isConnected) return
          e.preventDefault()
          returnTo.focus()
        }}
        {...props}
      >
        <div className={cn('flex items-start gap-3', fill && 'px-5')}>
          <div className="min-w-0 flex-1">
            <DialogPrimitive.Title className="flex items-center gap-2 text-lg font-semibold">
              {titleIcon}
              <span className="min-w-0 truncate">{title}</span>
            </DialogPrimitive.Title>
            {description ? (
              <DialogPrimitive.Description className="mt-1 text-sm text-fg-muted">{description}</DialogPrimitive.Description>
            ) : (
              <DialogPrimitive.Description className="sr-only">{title}</DialogPrimitive.Description>
            )}
          </div>
          {/* As high as the close button, whatever their size, so the title stays where it is without them. */}
          {actions ? <div className="flex h-7 shrink-0 items-center gap-2">{actions}</div> : null}
          <DialogPrimitive.Close
            ref={closer}
            className="rounded-md p-1 text-fg-muted hover:bg-surface-muted hover:text-fg"
            aria-label="Close"
          >
            <X className="size-5" />
          </DialogPrimitive.Close>
        </div>
        {back ? <BackLayer close={() => closer.current?.click()} /> : null}
        {fill ? (
          <div
            className={cn(
              'min-h-0 flex-1 overflow-y-auto pb-[env(safe-area-inset-bottom)]',
              fill === 'padded' && 'px-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]',
            )}
          >
            {children}
          </div>
        ) : (
          children
        )}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  )
}

/**
 * The end of a dialog's form that can be longer than a phone: its button, and what must be read before it is pressed. On a
 * phone it stays at the sheet's lower edge while the form scrolls under it, with a rule above it as long as there is more
 * below. With a keyboard open (the page is that much lower then, `interactive-widget`) it goes along with the form: it
 * would take too much of what is left. The last child of a column with `gap-4`.
 */
export function DialogFoot({ children }: { children: ReactNode }) {
  const stays = useMediaQuery(TALL_PHONE_QUERY)
  const end = useRef<HTMLDivElement>(null)
  const [more, setMore] = useState(false)
  useEffect(() => {
    if (!end.current || typeof IntersectionObserver === 'undefined') return
    const seen = new IntersectionObserver(([entry]) => setMore(!entry!.isIntersecting))
    seen.observe(end.current)
    return () => seen.disconnect()
  }, [])
  return (
    <>
      <div
        data-dialog-foot=""
        data-more={more ? '' : undefined}
        className={cn(
          '-mx-5 -mt-3 flex flex-col gap-2 border-t border-transparent bg-surface px-5 pt-3',
          // Its ground goes on below it, over the room the sheet keeps at its end.
          stays && 'sticky bottom-0 z-10 after:absolute after:inset-x-0 after:top-full after:h-10 after:bg-surface data-more:border-border',
        )}
      >
        {children}
      </div>
      {/* where the form ends: out of sight, there is more below */}
      <div ref={end} aria-hidden className="-mt-4 h-px" />
    </>
  )
}
