import { useLayoutEffect, type RefObject } from 'react'
import { stayHere } from '../follow-store'
import { standing, type GroupNode } from '../model/list'
import { useListMemory, useListPrefs } from '../store'
import { scrollerOf } from './use-fold-anchor'

/**
 * The list goes to the chosen tab's session (`useListFollow`): its project's group (and the forks it is among) unfolded,
 * the group's header at the top, then on only as far as the session's own row needs. All of it in the commit that shows
 * the session, before its paint: the fold and the scroll never show apart. Returns whether it goes there in this draw.
 *
 * `follow`: the open session's tab was chosen, and the list has still to go to it. `memory`: where the list keeps its
 * scroll position, set here too, as the list puts it back when what it shows changes (`useScrollMemory`). `wentTo`: told
 * the session it went to.
 */
export function useFollowedGroup(
  root: RefObject<HTMLElement | null>,
  tree: GroupNode[],
  {
    selectedKey,
    follow,
    memory,
    wentTo,
  }: { selectedKey?: string; follow: boolean; memory?: string; wentTo: RefObject<string | undefined> },
): boolean {
  const at = follow ? standing(tree, selectedKey) : null

  useLayoutEffect(() => {
    if (!at) return
    // Drawn again at once, still before the paint: then there is a row to go to.
    const folded = [...(at.group.folded ? [at.group.key] : []), ...at.rows.slice(0, -1).flatMap((r) => (r.forksOpen ? [] : [r.forksKey]))]
    if (folded.length) return folded.forEach(useListPrefs.getState().toggleCollapsed)
    const row = root.current?.querySelector<HTMLElement>(`[data-row="${CSS.escape(at.rows.at(-1)!.key)}"]`)
    const section = row?.closest('section')
    const box = scrollerOf(root.current)
    if (!row || !section || !box) return
    stayHere()
    const view = box.getBoundingClientRect()
    const top = section.getBoundingClientRect().top - view.top
    const below = row.getBoundingClientRect().bottom - top - view.bottom // what the view would cut off of the row
    box.scrollTop += top + Math.max(0, below)
    wentTo.current = selectedKey
    if (memory !== undefined) useListMemory.setState((s) => ({ positions: { ...s.positions, [memory]: box.scrollTop } }))
  })
  return at !== null
}
