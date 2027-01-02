import { FastForward } from 'lucide-react'
import { useId } from 'react'
import { Button } from '@/components/ui/button'
import { ToolbarChip, ToolbarPill } from '@/components/ui/composer-toolbar'
import { keepFocus } from '@/components/ui/gesture'
import { ink } from '@/components/ui/intents'
import type { useSendNow } from '../hooks/use-send-now'

type Now = ReturnType<typeof useSendNow>

/** What sending now does besides, said in full. */
export const CUTS_IN = 'Cuts in now: a reply being written stops; a running command moves to the background.'
const CLEAR_FIRST = 'Clear the terminal’s input box to send now.'

/** Its one look, under its message and in the toolbar: an icon and words in the accent's ink, on no ground of its own, so
 *  it is found and yet no bigger than what is around it. Filled with the accent is Send alone. */
const LOOK = { variant: 'ghost', tone: 'accent' } as const

/** Sends what waits in the agent's queue in at once (`useSendNow`), under the message that waits; nothing while nothing
 *  can be. Part of the line it stands in: its text size, a small button (a 40 px target under a finger all the same). */
export function SendNowButton({ now }: { now: Now }) {
  if (now.queue !== 'ready') return null
  return (
    <Button {...LOOK} size="xs" disabled={now.sending} onPointerDown={keepFocus} onClick={now.send}>
      <FastForward aria-hidden />
      {now.sending ? 'Sending…' : 'Send now'}
    </Button>
  )
}

/** The line under it, said in full (a phone shows no tooltip): what sending now does besides; in the button's
 *  place, what must be cleared first. */
export function SendNowLine({ now }: { now: Now }) {
  if (now.queue === 'ready') return <p className={ink.meta}>{CUTS_IN}</p>
  if (now.queue === 'draft') return <p className={ink.meta}>{CLEAR_FIRST}</p>
  return null
}

/** Send now in the composer's toolbar, while a message is queued: "Send now". What it does besides is its
 *  accessible description, for a screen reader, and its tooltip (as the toolbar's other controls have); the
 *  owner dropped the 0.1.246 rule that the effect shows in its words. While text is typed in the terminal's
 *  input box: what to do first, in its place (`short`: a phone's room, "Queued"). `icon`: false beside Live's chip,
 *  which leaves it little room on a phone; its words come first. */
export function SendNowChip({ now, short, icon = true }: { now: Now; short: boolean; icon?: boolean }) {
  const described = useId()
  if (now.queue === 'draft')
    return (
      <ToolbarChip tone="muted" title={CLEAR_FIRST} aria-label={`A message is queued. ${CLEAR_FIRST}`}>
        <span className="min-w-0 truncate px-3">{short ? 'Queued' : 'Queued · clear the terminal input'}</span>
      </ToolbarChip>
    )
  if (now.queue !== 'ready') return null
  return (
    <>
      <ToolbarPill
        {...LOOK}
        className={icon ? 'px-2' : undefined}
        disabled={now.sending}
        aria-describedby={described}
        title={CUTS_IN}
        onPointerDown={keepFocus}
        onClick={now.send}
      >
        {icon ? <FastForward aria-hidden /> : null}
        <span className="min-w-0 truncate">{now.sending ? 'Sending…' : 'Send now'}</span>
      </ToolbarPill>
      <span id={described} hidden>
        {CUTS_IN}
      </span>
    </>
  )
}
