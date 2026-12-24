import { Plus } from 'lucide-react'
import { useMemo, type MouseEvent } from 'react'
import type { ControlSize } from '@/components/ui/button'
import { HeaderButton } from '@/components/ui/header-link'
import { useNodeNames } from '@/lib/daemons/use-nodes'
import type { SessionEntry } from '../model/facets'
import { inFilter, presetForFilter } from '../model/new-here'
import type { SessionQuery } from '../model/query'
import { useNewSessionRequest } from '../store'
import { NewSessionDialog } from './new-session-dialog'

/** The list header's "+": a new session with what the list is filtered to filled in (`NewSessionHost`), as its name
 *  says; a blank one when it is not. The blank one's dialog stays mounted whatever the filter matches meanwhile: what is
 *  typed in it, or starting, is kept. */
export function NewSessionButton({ entries, query, size }: { entries: SessionEntry[]; query: SessionQuery; size: ControlSize }) {
  const start = useNewSessionRequest((s) => s.start)
  const like = useMemo(() => inFilter(entries, query), [entries, query])
  const nodes = useNodeNames(like[0]?.daemon.id ?? '')
  const filled = presetForFilter(like, nodes, query)
  const startFilled = (e: MouseEvent) => {
    if (!filled) return
    e.preventDefault() // not the blank dialog this button opens otherwise
    start(filled.preset)
  }
  return (
    <NewSessionDialog trigger={<HeaderButton icon={<Plus />} label={filled?.label ?? 'New session'} size={size} onClick={startFilled} />} />
  )
}
