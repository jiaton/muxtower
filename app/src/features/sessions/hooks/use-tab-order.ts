import { useIsMutating } from '@tanstack/react-query'
import { useEffect, useMemo, useRef } from 'react'
import { PIN } from '../api/use-session-marks'
import type { SessionEntry } from '../model/facets'
import { hear, orderTabs, orderToKeep, type Heard, type Tabs } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

/** The order of the pinned sessions, the same for the tabs and for the swipe along the title bar: `ids`, those there are
 *  now (`tabs`), of the whole `order` this browser keeps. It is kept from here, also while no tabs show. */
export function useTabOrder({
  entries,
  tabs,
  loading = false,
  projectOrder,
  orderKnown,
}: {
  entries: SessionEntry[]
  tabs: Tabs
  /** Some of the sessions are still to come. */
  loading?: boolean
  /** The owner's order of projects, and whether it is known yet. */
  projectOrder: string[]
  orderKnown: boolean
}): { order: string[]; ids: string[] } {
  const kept = useSessionTabs((s) => s.order)
  const setOrder = useSessionTabs((s) => s.setOrder)
  const order = useMemo(() => orderTabs(kept, entries, projectOrder), [kept, entries, projectOrder])
  const ids = useMemo(() => order.filter((key) => tabs.has(key)), [order, tabs])
  // Kept once all that decides the first order is here, and no pin is on its way: one put back keeps its place. Not on a
  // change of the order itself: that was this window's drag, or another window (`orderToKeep`).
  const pinning = useIsMutating({ mutationKey: PIN }) > 0
  const heard = useRef<Heard>(new Map())
  useEffect(() => {
    if (loading || !orderKnown || pinning) return
    const before = heard.current
    heard.current = hear(before, entries)
    const next = orderToKeep(useSessionTabs.getState().order, before, heard.current, entries, projectOrder)
    if (next) setOrder(next)
  }, [loading, orderKnown, pinning, entries, projectOrder, setOrder])
  return { order, ids }
}
