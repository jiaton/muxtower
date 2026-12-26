import { useCallback, useEffect, useLayoutEffect, useRef, type MouseEvent, type RefObject } from 'react'
import { useListFollow } from '../follow-store'
import { standing, type GroupNode } from '../model/list'
import { useListMemory, useListPrefs } from '../store'
import { scrollerOf } from './use-fold-anchor'

const rowOf = (root: HTMLElement | null, key: string) => root?.querySelector<HTMLElement>(`[data-row="${CSS.escape(key)}"]`) ?? null

/** What a click on opens the session: its row, or its line among the side chats of the row that holds it. */
const openerOf = (root: HTMLElement | null, key: string) =>
  rowOf(root, key) ?? root?.querySelector<HTMLElement>(`[data-side-chat="${CSS.escape(key)}"]`) ?? null

/**
 * The list goes to the chosen tab's session (`useListFollow`): its project's group (and the forks it is among) unfolded,
 * the group's header at the top, then on only as far as the session's own row needs. All of it in the commit that shows
 * the session, before its paint: heights and scroll never show apart.
 *
 * That group's sessions are a line each while one of them is open (`lines`, its id). A click on one of them changes the
 * heights above it, and so does one on any row while the chosen session is a `guest` (in its group only while it is
 * open): the list scrolls by as much, so that the row (or side chat) clicked stays under the pointer (`onClickCapture`),
 * as far as there is room to scroll.
 *
 * `follow`: given while the list shows what a chosen tab makes it show; `chosen`, the open session's was the last.
 * `memory`: where the list keeps its scroll position, set here too, as the list puts it back when what it shows changes
 * (`useScrollMemory`). `wentTo`: told the session it went to.
 */
export function useFollowedGroup(
  root: RefObject<HTMLElement | null>,
  tree: GroupNode[],
  {
    selectedKey,
    follow,
    memory,
    wentTo,
  }: {
    selectedKey?: string
    follow?: { chosen: boolean; guest?: boolean }
    memory?: string
    wentTo?: RefObject<string | undefined>
  },
) {
  const chosen = Boolean(follow?.chosen)
  const guest = Boolean(follow?.guest)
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
    if (wentTo) wentTo.current = selectedKey
    if (memory !== undefined) useListMemory.setState((s) => ({ positions: { ...s.positions, [memory]: box.scrollTop } }))
  })

  /** The row or side chat clicked last while a click changes the heights, where it stood in the list, and how far that is
   *  scrolled: as it was before the heights change, for near its end the browser itself then scrolls a list that is
   *  briefly shorter. */
  const clicked = useRef<{ key: string; top: number; scrolled: number; stop: () => void } | null>(null)
  const topOf = useCallback(
    (key: string) => {
      const [row, box] = [openerOf(root.current, key), scrollerOf(root.current)]
      return row && box ? { box, top: row.getBoundingClientRect().top + box.scrollTop } : null
    },
    [root],
  )
  useLayoutEffect(() => {
    const was = clicked.current
    was?.stop()
    clicked.current = null
    if (!was || was.key !== selectedKey) return
    const now = topOf(was.key)
    if (now) now.box.scrollTop = was.scrolled + now.top - was.top
  }, [selectedKey, topOf])
  useEffect(() => () => clicked.current?.stop(), [])
  const onClickCapture = useCallback(
    (e: MouseEvent) => {
      clicked.current?.stop()
      clicked.current = null
      if (e.ctrlKey || e.metaKey || e.shiftKey || !(guest || root.current?.querySelector('[data-one-line]'))) return false
      const target = e.target as Element
      const key =
        target.closest<HTMLElement>('[data-side-chat]')?.dataset.sideChat ??
        target.closest('[data-row-link]')?.closest<HTMLElement>('[data-row]')?.dataset.row
      const found = key ? topOf(key) : null
      if (!key || !found) return false
      const { box, top } = found
      const at = { key, top, scrolled: box.scrollTop, stop: () => box.removeEventListener('scroll', onScroll) }
      const onScroll = () => (at.scrolled = box.scrollTop) // the owner's, until the session is open
      box.addEventListener('scroll', onScroll, { passive: true })
      clicked.current = at
      return true
    },
    [root, topOf, guest],
  )
  return { lines, still: goes, onClickCapture }
}
