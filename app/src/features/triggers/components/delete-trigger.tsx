import { Trash2 } from 'lucide-react'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { useDeleteTrigger } from '../api/use-triggers'
import type { TriggerEntry } from '../model/order'

/** Asks before a trigger is deleted. */
export function DeleteTrigger({ entry: { daemon, trigger }, onClose }: { entry: TriggerEntry; onClose: () => void }) {
  const remove = useDeleteTrigger(daemon.id)
  return (
    <ConfirmDialog
      weight="destructive" // its history goes with it
      title={`Delete ${trigger.name}?`}
      description={
        trigger.plan
          ? 'Its history goes with it. This cannot be undone.'
          : 'Its secret stops working and its log goes with it. This cannot be undone.'
      }
      action={
        <>
          <Trash2 /> Delete
        </>
      }
      progress={remove}
      onConfirm={() => remove.mutate(trigger.id, { onSuccess: onClose })}
      onCancel={onClose}
    />
  )
}
