import { useMemo } from 'react'
import { useInstall } from '@/features/install/components/install-app'
import { usePlanUsage } from '@/features/plan-usage/api/use-plan-usage'
import { isRead, isReported } from '@/features/plan-usage/model/plan-usage'
import { useDaemonsStore } from '@/lib/daemons/store'
import { isHub } from '../panels/machines'
import { panel } from '../panels/registry'
import { useNeverTabs } from '@/features/sessions/tabs-room'
import { SESSION_TABS, THRESHOLD } from './device-rows'
import type { PageCategory } from './page-model'
import { searchIndex, type SearchEntry } from './search'

/** What a search of the settings can find: every row and panel of the page but those that draw nothing now, by the
 *  conditions they are drawn by (one not known yet counts as nothing). */
export function useSearchEntries(categories: PageCategory[]): SearchEntry[] {
  const plan = usePlanUsage().data
  const read = isRead(plan)
  const reported = isReported(plan)
  const installs = useInstall() !== null
  const noTabs = useNeverTabs()
  const hub = useDaemonsStore((s) => s.daemons.some(isHub))
  return useMemo(() => {
    const shown = ({ target }: SearchEntry) => {
      if (target.kind === 'row') return target.key === THRESHOLD.key ? read : target.key !== SESSION_TABS.key || !noTabs
      if (target.id === 'plan-accounts') return reported
      if (target.id === 'install') return installs
      const found = panel(target.id)
      return hub || !(found?.hub || found?.hubs)
    }
    return searchIndex(categories, panel).filter(shown)
  }, [categories, read, reported, installs, noTabs, hub])
}
