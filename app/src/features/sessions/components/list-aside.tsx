import { useNavigate } from '@tanstack/react-router'
import { Undo2, X } from 'lucide-react'
import { useEffect } from 'react'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { cn } from '@/lib/cn'
import { forgetAside, onlyChip, useListFollow } from '../follow-store'
import { EVERYTHING, narrows, narrowsChip, sameSearch, wordsOf, type ListSearch } from '../model/search'
import { withoutDeletedChip, type ChipGroup } from '../model/chip-groups'
import { DEFAULT_GROUP, GROUP_LABEL, groupOf } from '../model/query'
import { useListPrefs } from '../store'

/** The way back to what the list showed before a chosen tab, a notification or the search moved it. */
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
  // Narrowed again since, in another way: the old one is no longer where to go back to. Not by a chip: a tab chooses one
  // too, and one chosen by hand forgets it (`useChipSwitch`).
  const other = aside !== null && narrowsChip(search) && !sameSearch(aside, search)
  useEffect(() => {
    if (other) forgetAside()
  }, [other])
  if (!aside || !shown) return null
  const own = groupOf(saved) ?? DEFAULT_GROUP
  const group = aside.group ?? own
  if (search.chip && onlyChip(aside, own)) return null
  if (group === 'project' && !narrows(aside)) return null // its chip is deleted: what is left of it is what shows
  const words = wordsOf(aside, group, chips ?? [])
  // Said beside a chip, which may be the one shown now, and never cut off.
  const grouped = aside.chip && group !== 'project' ? `, by ${GROUP_LABEL[group].toLowerCase()}` : ''
  const back = () => {
    forgetAside()
    void navigate({ to: '.', search: (kept) => ({ ...kept, ...EVERYTHING, group: undefined, ...aside }) })
  }
  return (
    <div data-component="list aside" className={cn(look.pill, ink.meta, 'flex max-w-full items-center gap-1 self-start py-0.5 pr-1 pl-1')}>
      <Button variant="ghost" size="xs" round className="min-w-0" onClick={back} title={`Back to ${words}${grouped}`}>
        <Undo2 aria-hidden />
        <span className="flex min-w-0">
          <span className="truncate">Back to {words}</span>
          {grouped ? <span className="shrink-0 whitespace-pre">{grouped}</span> : null}
        </span>
      </Button>
      <Button variant="ghost" size="icon-xs" round aria-label={`Forget ${words}${grouped}`} title="Forget it" onClick={forgetAside}>
        <X aria-hidden />
      </Button>
    </div>
  )
}
