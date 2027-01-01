import { MoreHorizontal, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import type { TriggerAction } from '../hooks/use-trigger-actions'
import type { TriggerEntry } from '../model/order'
import { DeleteTrigger } from './delete-trigger'

/** A trigger's "⋯": what can be done with it now (`useTriggerActions`), and Delete, which asks first. */
export function TriggerMenu({ entry, actions }: { entry: TriggerEntry; actions: readonly TriggerAction[] }) {
  const [asking, setAsking] = useState(false)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon-sm" aria-label={`More for ${entry.trigger.name}`} title="More">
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
      {asking ? <DeleteTrigger entry={entry} onClose={() => setAsking(false)} /> : null}
    </>
  )
}
