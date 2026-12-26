import { useLayoutEffect, type RefObject } from 'react'
import { useListFollow } from '../follow-store'
import { standing, type GroupNode } from '../model/list'
import { useListMemory, useListPrefs } from '../store'
import { scrollerOf } from './use-fold-anchor'

const rowOf = (root: HTMLElement | null, key: string) => root?.querySelector<HTMLElement>(`[data-row="${CSS.escape(key)}"]`) ?? null

/**
 * The list goes to the chosen tab's session (`useListFollow`): its project's group (and the forks it is among) unfolded,
 * the group's header at the top, then on only as far as the session's own row needs. All of it in the commit that shows
 * the session, before its paint: heights and scroll never show apart.
 *
 * That group's sessions are a line each while one of them is open (`lines`, its id).
 *
 * `follow`: given while the list shows what a chosen tab makes it show; `chosen`, the open session's was the last. `memory`: where the list keeps its scroll position, set
 * here too, as the list puts it back when what it shows changes (`useScrollMemory`).
 */
export function useFollowedGroup(
  root: RefObject<HTMLElement | null>,
  tree: GroupNode[],
  { selectedKey, follow, memory }: { selectedKey?: string; follow?: { chosen: boolean }; memory?: string },
) {
  const chosen = Boolean(follow?.chosen)
  const group = useListFollow((s) => s.group)
  const pending = useListFollow((s) => s.pending)
  const at = follow ? standing(tree, selectedKey) : null
  const goes = at !== null && pending && chosen
  const lines = at?.group.placeKind === 'project' && (chosen || group === at.group.id) ? at.group.id : undefined

  useLayoutEffect(() => {
    if (!goes) return
    // Drawn again at once, still before the paint: then there is a row to go to.
    const folded = [...(at.group.folded ? [at.group.key] : []), ...at.rows.slice(0, -1).flatMap((r) => (r.forksOpen ? [] : [r.forksKey]))]
    if (folded.length) return folded.forEach(useListPrefs.getState().toggleCollapsed)
    const row = rowOf(root.current, at.rows.at(-1)!.key)
    const section = row?.closest('section')
    const box = scrollerOf(root.current)
    if (!row || !section || !box) return
    useListFollow.setState({ pending: false, group: at.group.id })
    const view = box.getBoundingClientRect()
    const top = section.getBoundingClientRect().top - view.top
    const below = row.getBoundingClientRect().bottom - top - view.bottom // what the view would cut off of the row
    box.scrollTop += top + Math.max(0, below)
    if (memory !== undefined) useListMemory.setState((s) => ({ positions: { ...s.positions, [memory]: box.scrollTop } }))
  })

  return { lines, still: goes }
}
