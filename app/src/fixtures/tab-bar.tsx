import { SessionTabBar } from '@/features/sessions/components/session-tab-bar'
import { useChooseTab } from '@/features/sessions/hooks/use-choose-tab'
import { useTabOrder } from '@/features/sessions/hooks/use-tab-order'
import type { SessionEntry } from '@/features/sessions/model/facets'
import { tabsOf } from '@/features/sessions/model/tabs'

const NONE: string[] = []

/** The tab bar as the sessions' layout has it: its order, and what a tab does. */
export function TabBar({
  entries,
  open,
  loading,
  projectOrder = NONE,
  orderKnown = true,
}: {
  entries: SessionEntry[]
  open?: { daemonId: string; sessionId: string }
  loading?: boolean
  projectOrder?: string[]
  orderKnown?: boolean
}) {
  const tabs = tabsOf(entries)
  const order = useTabOrder({ entries, tabs, loading, projectOrder, orderKnown })
  return <SessionTabBar entries={entries} tabs={tabs} {...order} open={open} loading={loading} onChoose={useChooseTab(entries, [])} />
}
