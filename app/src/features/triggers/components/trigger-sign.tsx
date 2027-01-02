import { AlarmClock, MessagesSquare, Webhook } from 'lucide-react'
import type { SignKind } from '../model/timing'

const SIGNS = { clock: AlarmClock, session: MessagesSquare, outside: Webhook } as const

/** What sets a trigger off, as a sign: the clock is a timer's alone; two speech bubbles: what a session does; else an
 *  event from outside. */
export function TriggerSign({ kind, className }: { kind: SignKind; className?: string }) {
  const Icon = SIGNS[kind]
  return <Icon aria-hidden className={className} />
}
