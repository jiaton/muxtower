import type { Trigger } from '@/lib/api/types'
import { useDaemon } from '@/lib/daemons/store'
import { useTimers } from '../api/use-triggers'
import { TriggerDialog } from './trigger-dialog'
import { TriggerEditor } from './trigger-editor'

/** A trigger's form as its hub knows it: today's dialog where it is from before timers. */
export function EditTrigger({ daemonId, trigger, onClose }: { daemonId: string; trigger: Trigger; onClose: () => void }) {
  const daemon = useDaemon(daemonId)
  const timers = useTimers(daemonId)
  if (timers.isPending) return null
  if (timers.data && daemon) return <TriggerEditor hubs={[daemon]} trigger={trigger} onClose={onClose} />
  return <TriggerDialog daemonId={daemonId} trigger={trigger} onClose={onClose} />
}
