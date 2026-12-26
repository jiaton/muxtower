import { create } from 'zustand'
import { narrows, type ListSearch } from './model/search'

interface ListFollow {
  /** The session whose tab was chosen last (`tabKey`): the list shows its project's group, while it is the open one. */
  key: string | null
  /** The list has still to go to it, once it is the open session and listed. Not any more once the owner used the list
   *  meanwhile: it would move under their hand. */
  pending: boolean
  /** The group of the list it was found in (`GroupNode.id`): its sessions stay a line each while one of them is open. */
  group: string | null
  /** What the list showed before a tab moved it, to go back to. */
  aside: ListSearch | null
}

/** What the session list does for a chosen tab. For this visit only: never stored. */
export const useListFollow = create<ListFollow>()(() => ({ key: null, pending: false, group: null, aside: null }))

/** A tab is chosen while the list shows `search`, grouped as `grouped` says: it is put aside when the list has to change
 *  for the tab. */
export function followTab(key: string, search: ListSearch, grouped: boolean): void {
  useListFollow.setState((s) => ({ key, pending: true, aside: narrows(search) || !grouped ? search : s.aside }))
}

/** The owner used the list (the wheel, a finger, the pointer, a key). */
export function stayHere(): void {
  if (useListFollow.getState().pending) useListFollow.setState({ pending: false })
}

export const forgetAside = () => useListFollow.setState({ aside: null })
