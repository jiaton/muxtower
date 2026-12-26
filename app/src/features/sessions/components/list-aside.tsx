import { useNavigate } from '@tanstack/react-router'
import { Undo2, X } from 'lucide-react'
import { useEffect } from 'react'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { cn } from '@/lib/cn'
import { forgetAside, useListFollow } from '../follow-store'
import { EVERYTHING, narrows, wordsOf, type ListSearch } from '../model/search'
import { withoutDeletedChip, type ChipGroup } from '../model/chip-groups'
import { DEFAULT_GROUP, groupOf } from '../model/query'
import { useListPrefs } from '../store'

/** The way back to what the list showed before a chosen tab moved it. */
export function ListAside({
  chips,
  search,
  shown,
}: {
  /** The second row's groups; null while not known. */
  chips: ChipGroup[] | null
  /** What the list shows now; `shown`: that is what a tab makes it show. */
  search: ListSearch
  shown: boolean
}) {
  const navigate = useNavigate()
  const kept = useListFollow((s) => s.aside)
  const aside = kept && withoutDeletedChip(kept, chips)
  const saved = useListPrefs((s) => s.group)
  // Narrowed again since, in another way: the old one is no longer where to go back to.
  const other = aside !== null && narrows(search) && JSON.stringify(aside) !== JSON.stringify(search)
  useEffect(() => {
    if (other) forgetAside()
  }, [other])
  if (!aside || !shown) return null
  const group = aside.group ?? groupOf(saved) ?? DEFAULT_GROUP
  if (group === 'project' && !narrows(aside)) return null // its chip is deleted: what is left of it is what shows
  const words = wordsOf(aside, group, chips ?? [])
  const back = () => {
    forgetAside()
    void navigate({ to: '.', search: (kept) => ({ ...kept, ...EVERYTHING, group: undefined, ...aside }) })
  }
  return (
    <div data-component="list aside" className={cn(look.pill, ink.meta, 'flex max-w-full items-center gap-1 self-start py-0.5 pr-1 pl-1')}>
      <Button variant="ghost" size="xs" round className="min-w-0" onClick={back} title={`Back to ${words}`}>
        <Undo2 aria-hidden />
        <span className="truncate">Back to {words}</span>
      </Button>
      <Button variant="ghost" size="icon-xs" round aria-label={`Forget ${words}`} title="Forget it" onClick={forgetAside}>
        <X aria-hidden />
      </Button>
    </div>
  )
}
