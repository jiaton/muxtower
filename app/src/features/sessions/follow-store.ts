import { create } from 'zustand'
import type { GroupBy } from './model/query'
import { narrowsChip, type ListSearch } from './model/search'

interface ListFollow {
  /** The session whose tab was chosen (`tabKey`), while the list has still to go to it: until it is the open session and
   *  listed. Not any more once the owner used the list meanwhile: it would move under their hand. */
  to: string | null
  /** What the list showed before a tab moved it, to go back to. */
  aside: ListSearch | null
}

/** What the session list does for a chosen tab. For this visit only: never stored. */
export const useListFollow = create<ListFollow>()(() => ({ to: null, aside: null }))

/** Only a chip, by project: the chips themselves are the way back to it from another. `own`: the grouping kept on the device. */
export const onlyChip = (search: ListSearch, own: GroupBy): boolean =>
  Boolean(search.chip) && !narrowsChip(search) && (search.group ?? own) === 'project'

/** A tab is chosen while the list shows `search`, and takes it to `chip` (none: All sessions): it is put aside when more
 *  has to change for the tab than the chip. */
export function followTab(to: string, search: ListSearch, own: GroupBy, chip?: string): void {
  useListFollow.setState((s) => {
    if (narrowsChip(search) || (search.group ?? own) !== 'project' || (search.chip && !chip)) return { to, aside: search }
    return { to, aside: chip && s.aside && onlyChip(s.aside, own) ? null : s.aside }
  })
}

/** The list is there, or the owner used it (the wheel, a finger, the pointer, a key). */
export function stayHere(): void {
  if (useListFollow.getState().to) useListFollow.setState({ to: null })
}

export const forgetAside = () => useListFollow.setState({ aside: null })
