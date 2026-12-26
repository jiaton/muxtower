import { useCallback, useEffect, useLayoutEffect, useRef, type MouseEvent, type RefObject } from 'react'
import { endChoice, useListFollow } from '../follow-store'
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
 * the session, before its paint: the fold and the scroll never show apart.
 *
 * While that session is a `guest` (in its group only while it is open), a click on another takes its row away from there:
 * the list scrolls by as much, so that the row (or side chat) clicked stays under the pointer (`onClickCapture`), as far
 * as there is room to scroll. And a click that opens the chosen session itself, from its row and not its tab, ends the
 * choice: the session stays where it was clicked, among the pinned say.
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
  const pending = useListFollow((s) => s.pending)
  const at = follow ? standing(tree, selectedKey) : null
  const goes = at !== null && pending && chosen

  useLayoutEffect(() => {
    if (!goes) return
    // Drawn again at once, still before the paint: then there is a row to go to.
    const folded = [...(at.group.folded ? [at.group.key] : []), ...at.rows.slice(0, -1).flatMap((r) => (r.forksOpen ? [] : [r.forksKey]))]
    if (folded.length) return folded.forEach(useListPrefs.getState().toggleCollapsed)
    const row = rowOf(root.current, at.rows.at(-1)!.key)
    const section = row?.closest('section')
    const box = scrollerOf(root.current)
    if (!row || !section || !box) return
    useListFollow.setState({ pending: false })
    const view = box.getBoundingClientRect()
    const top = section.getBoundingClientRect().top - view.top
    const below = row.getBoundingClientRect().bottom - top - view.bottom // what the view would cut off of the row
    box.scrollTop += top + Math.max(0, below)
    if (wentTo) wentTo.current = selectedKey
    if (memory !== undefined) useListMemory.setState((s) => ({ positions: { ...s.positions, [memory]: box.scrollTop } }))
  })

  /** The row or side chat clicked last while the open session is a guest, where it stood in the list, and how far that is
   *  scrolled: as it was before the guest leaves, for near its end the browser itself then scrolls the shorter list. */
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
      if (e.ctrlKey || e.metaKey || e.shiftKey) return false
      const target = e.target as Element
      const key =
        target.closest<HTMLElement>('[data-side-chat]')?.dataset.sideChat ??
        target.closest('[data-row-link]')?.closest<HTMLElement>('[data-row]')?.dataset.row
      if (key && key !== selectedKey) endChoice(key)
      const found = key && guest ? topOf(key) : null
      if (!key || !found) return false
      const { box, top } = found
      const at = { key, top, scrolled: box.scrollTop, stop: () => box.removeEventListener('scroll', onScroll) }
      const onScroll = () => (at.scrolled = box.scrollTop) // the owner's, until the session is open
      box.addEventListener('scroll', onScroll, { passive: true })
      clicked.current = at
      return true
    },
    [root, topOf, guest, selectedKey],
  )
  return { still: goes, onClickCapture }
}
