import { Plus } from 'lucide-react'
import { useMemo } from 'react'
import type { ControlSize } from '@/components/ui/button'
import { HeaderButton } from '@/components/ui/header-link'
import { useNodeNames } from '@/lib/daemons/use-nodes'
import type { SessionEntry } from '../model/facets'
import { inFilter, presetForFilter } from '../model/new-here'
import type { SessionQuery } from '../model/query'
import { useNewSessionRequest } from '../store'
import { NewSessionDialog } from './new-session-dialog'

/** The list header's "+": a new session with what the list is filtered to filled in, as its name says; a blank one
 *  when it is not. */
export function NewSessionButton({ entries, query, size }: { entries: SessionEntry[]; query: SessionQuery; size: ControlSize }) {
  const start = useNewSessionRequest((s) => s.start)
  const like = useMemo(() => inFilter(entries, query), [entries, query])
  const nodes = useNodeNames(like[0]?.daemon.id ?? '')
  const filled = presetForFilter(like, nodes, query)
  if (filled) return <HeaderButton icon={<Plus />} label={filled.label} size={size} onClick={() => start(filled.preset)} />
  return <NewSessionDialog trigger={<HeaderButton icon={<Plus />} label="New session" size={size} />} />
}
