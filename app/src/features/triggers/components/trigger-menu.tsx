import { MoreHorizontal, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useDeleteTrigger } from '../api/use-triggers'
import type { TriggerAction } from '../hooks/use-trigger-actions'
import type { TriggerEntry } from '../model/order'

/** A trigger's "⋯": what can be done with it now (`useTriggerActions`), and Delete, which asks first. */
export function TriggerMenu({ entry: { daemon, trigger }, actions }: { entry: TriggerEntry; actions: readonly TriggerAction[] }) {
  const [asking, setAsking] = useState(false)
  const remove = useDeleteTrigger(daemon.id)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon-sm" aria-label={`More for ${trigger.name}`} title="More">
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {actions.map((a) => (
            <DropdownMenuItem key={a.id} icon={a.icon} shortcut={a.key} onSelect={a.act}>
              {a.label}
            </DropdownMenuItem>
          ))}
          {actions.length ? <DropdownMenuSeparator /> : null}
          <DropdownMenuItem icon={Trash2} shortcut="x" tone="danger" onSelect={() => setAsking(true)}>
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      {asking ? (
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
          onConfirm={() => remove.mutate(trigger.id, { onSuccess: () => setAsking(false) })}
          onCancel={() => setAsking(false)}
        />
      ) : null}
    </>
  )
}
