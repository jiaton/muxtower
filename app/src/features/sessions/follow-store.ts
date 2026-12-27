import { create } from 'zustand'
import type { GroupBy } from './model/query'
import { narrowsChip, type ListSearch } from './model/search'

interface ListFollow {
  /** The session whose tab was chosen (`tabKey`), while the list has still to go to it: until it is the open session and
   *  listed. Not any more once the owner used the list meanwhile: it would move under their hand. */
  to: string | null
  /** What the list showed before a tab moved it, to go back to. */
  aside: ListSearch | null
  /** The list shown is the one before the chosen tab's, soon replaced whole (`useListAfter`): what is done with it says
   *  nothing about the one to come. */
  waits: boolean
}

/** What the session list does for a chosen tab. For this visit only: never stored. */
export const useListFollow = create<ListFollow>()(() => ({ to: null, aside: null, waits: false }))

/** Only a chip, by project: the chips themselves are the way back to it from another. `own`: the grouping kept on the device. */
export const onlyChip = (search: ListSearch, own: GroupBy): boolean =>
  Boolean(search.chip) && !narrowsChip(search) && (search.group ?? own) === 'project'

/** A tab is chosen while the list shows `search`, and takes it to `chip` (none: All sessions): it is put aside when more
 *  has to change for the tab than the chip. A mere chip left for All sessions too, but never over more than that. */
export function followTab(to: string, search: ListSearch, own: GroupBy, chip?: string): void {
  useListFollow.setState(({ aside }) => {
    if (narrowsChip(search) || (search.group ?? own) !== 'project') return { to, aside: search }
    const more = aside && !onlyChip(aside, own) ? aside : null
    return { to, aside: more ?? (chip ? null : search.chip ? search : aside) }
  })
}

/** The list is there, or the owner used it (the wheel, a finger, the pointer, a key). */
export function stayHere(): void {
  const { to, waits } = useListFollow.getState()
  if (to && !waits) useListFollow.setState({ to: null })
}

export const forgetAside = () => useListFollow.setState({ aside: null })
