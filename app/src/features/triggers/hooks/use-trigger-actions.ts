import { Pause, Pencil, Play, RotateCcw, type LucideIcon } from 'lucide-react'
import type { NewPlan, Trigger } from '@/lib/api/types'
import { useRunNow, useUpdateTrigger } from '../api/use-triggers'
import { isEnded, isRejected, type TriggerEntry } from '../model/order'
import { isUnreadable } from '../model/timing'

export interface TriggerAction {
  id: 'run' | 'pause' | 'resume' | 'again' | 'edit'
  label: string
  icon: LucideIcon
  /** the key that picks it in the menu */
  key: string
  act: () => void
}

/** An ended timer's plan, sent again as it is, starts anew; null where that time is over (once, or its last day is
 *  past): the owner picks another. */
export function planAgain(t: Trigger, now: number): NewPlan | null {
  const plan = t.plan!
  if (!plan.when || plan.when.kind === 'once') return null
  if (plan.ends.on && Date.parse(`${plan.ends.on}T23:59:59`) < now) return null
  return { when: plan.when, ends: plan.ends, tell: plan.tell }
}

/** What can be done with a trigger now, in the menu's order, the same in its row, opened, and in a session's sheet.
 *  `onEdit`: opens its form (none: not offered). Run now is a timer's, and refused while it is paused, has ended, or a
 *  run is already on its way: not offered then. A rejected one can only be changed or
 *  deleted; so can one whose schedule the hub cannot read: it is given another. */
export function useTriggerActions({ daemon, trigger: t }: TriggerEntry, onEdit?: () => void) {
  const update = useUpdateTrigger(daemon.id)
  const run = useRunNow(daemon.id)
  const patch = (fields: { enabled?: boolean; plan?: NewPlan }) =>
    update.mutate({ id: t.id, patch: { ...fields, clear_dedupe: false, clear_rate: false } })
  const actions: TriggerAction[] = []
  if (isEnded(t)) {
    const again = planAgain(t, Date.now())
    const act = again ? () => patch({ enabled: true, plan: again }) : onEdit
    if (act) actions.push({ id: 'again', label: 'Start again', icon: RotateCcw, key: 's', act })
  } else if (!isRejected(t) && !isUnreadable(t)) {
    if (t.plan && t.enabled && !t.run) actions.push({ id: 'run', label: 'Run now', icon: Play, key: 'r', act: () => run.mutate(t.id) })
    if (t.enabled) actions.push({ id: 'pause', label: 'Pause', icon: Pause, key: 'p', act: () => patch({ enabled: false }) })
    else actions.push({ id: 'resume', label: 'Resume', icon: Play, key: 'p', act: () => patch({ enabled: true }) })
  }
  if (onEdit) actions.push({ id: 'edit', label: isUnreadable(t) ? 'Set a time' : 'Edit', icon: Pencil, key: 'e', act: onEdit })
  return { actions, busy: update.isPending || run.isPending, error: update.error ?? run.error }
}
