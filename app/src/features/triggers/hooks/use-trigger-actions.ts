import { Gauge, Pause, Pencil, Play, RotateCcw, type LucideIcon } from 'lucide-react'
import { useState } from 'react'
import type { NewPlan } from '@/lib/api/types'
import { useFullPace, useRunNow, useUpdateTrigger, wroteThere, type WroteThere } from '../api/use-triggers'
import { planAgain } from '../model/form'
import { isEnded, isRejected, type TriggerEntry } from '../model/order'
import { heldBack, isUnreadable, waitsForDevice, waitsForQuiet } from '../model/timing'

export interface TriggerAction {
  id: 'run' | 'pace' | 'pause' | 'resume' | 'again' | 'edit'
  label: string
  icon: LucideIcon
  /** the key that picks it in the menu */
  key: string
  act: () => void
}

/** What can be done with a trigger now, in the menu's order, the same in its row, opened, and in a session's sheet.
 *  `onEdit`: opens its form (none: not offered). Run now is a timer's, and refused while it waits for approval, is paused, has ended, or a
 *  run is already on its way: not offered then, but where that one only waits for quiet, or for a device to take it, which Run now lets go. A rejected one can only be changed or
 *  deleted; so can one whose schedule the hub cannot read: it is given another.
 *  `question`: Run now waits for the owner's word (`FreshNow`), as the hub said they wrote there a short while ago. */
export function useTriggerActions({ daemon, trigger: t }: TriggerEntry, onEdit?: () => void) {
  const update = useUpdateTrigger(daemon.id)
  const run = useRunNow(daemon.id)
  const pace = useFullPace(daemon.id)
  const patch = (fields: { enabled?: boolean; plan?: NewPlan }) =>
    update.mutate({ id: t.id, patch: { ...fields, clear_dedupe: false, clear_rate: false } })
  const [wrote, setWrote] = useState<WroteThere | null>(null)
  const runNow = (seen?: string) =>
    run.mutate(
      { id: t.id, seen },
      {
        onSuccess: () => setWrote(null),
        // Written again since it was asked: the same question, with the newer time.
        onError: (error) => setWrote((was) => wroteThere(error) ?? was),
      },
    )
  const failed = wroteThere(run.error) ? null : run.error
  const actions: TriggerAction[] = []
  if (isEnded(t)) {
    const again = planAgain(t, Date.now())
    const act = again ? () => patch({ enabled: true, plan: again }) : onEdit
    if (act) actions.push({ id: 'again', label: 'Start again', icon: RotateCcw, key: 's', act })
  } else if (!isRejected(t) && !isUnreadable(t)) {
    if (t.plan && t.enabled && t.approval.state !== 'pending' && (!t.run || waitsForQuiet(t) || waitsForDevice(t.run)))
      actions.push({ id: 'run', label: 'Run now', icon: Play, key: 'r', act: () => runNow() })
    if (t.enabled && t.slowed) actions.push({ id: 'pace', label: 'Full pace', icon: Gauge, key: 'f', act: () => pace.mutate(t.id) })
    if (t.enabled) actions.push({ id: 'pause', label: 'Pause', icon: Pause, key: 'p', act: () => patch({ enabled: false }) })
    else actions.push({ id: 'resume', label: heldBack(t) ? 'Go on' : 'Resume', icon: Play, key: 'p', act: () => patch({ enabled: true }) })
  }
  if (onEdit) actions.push({ id: 'edit', label: isUnreadable(t) ? 'Set a time' : 'Edit', icon: Pencil, key: 'e', act: onEdit })
  const question = wrote && {
    ...wrote,
    progress: { isPending: run.isPending, error: failed },
    onConfirm: () => runNow(wrote.wroteAt),
    onCancel: () => {
      setWrote(null)
      run.reset()
    },
  }
  return {
    actions,
    busy: update.isPending || run.isPending || pace.isPending,
    error: update.error ?? pace.error ?? (wrote ? null : failed),
    question,
  }
}
