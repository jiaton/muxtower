import { create } from 'zustand'
import { narrows, type ListSearch } from './model/search'

interface ListFollow {
  /** The session whose tab was chosen (`tabKey`), while the list has still to go to it: until it is the open session and
   *  listed. Not any more once the owner used the list meanwhile: it would move under their hand. */
  to: string | null
  /** What the list showed before a tab moved it, to go back to. */
  aside: ListSearch | null
}

/** What the session list does for a chosen tab. For this visit only: never stored. */
export const useListFollow = create<ListFollow>()(() => ({ to: null, aside: null }))

/** A tab is chosen while the list shows `search`, grouped as `grouped` says: it is put aside when the list has to change
 *  for the tab. */
export function followTab(to: string, search: ListSearch, grouped: boolean): void {
  useListFollow.setState((s) => ({ to, aside: narrows(search) || !grouped ? search : s.aside }))
}

/** The list is there, or the owner used it (the wheel, a finger, the pointer, a key). */
export function stayHere(): void {
  if (useListFollow.getState().to) useListFollow.setState({ to: null })
}

export const forgetAside = () => useListFollow.setState({ aside: null })
