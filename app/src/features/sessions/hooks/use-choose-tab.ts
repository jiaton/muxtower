import { useNavigate, useRouter } from '@tanstack/react-router'
import { useCallback, useLayoutEffect, useRef } from 'react'
import { followTab } from '../follow-store'
import { belongingsOf } from '../model/belongs'
import { chipHolding, type ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { groupOf, DEFAULT_GROUP } from '../model/query'
import { EVERYTHING, parseListSearch } from '../model/search'
import { tabKeyOf } from '../model/tabs'
import { useListPrefs } from '../store'

/** Goes to a tab's session, and the list with it, in one step: the group of projects that holds it (`chipHolding`), or
 *  All sessions, by project, at that session's project. A search, a filter or another grouping is put aside (`ListAside`
 *  brings it back). The same function at each draw: it reads the sessions and groups when it is called. */
export function useChooseTab(entries: SessionEntry[], groups: ChipGroup[]) {
  const navigate = useNavigate()
  const router = useRouter()
  const now = useRef({ entries, groups })
  useLayoutEffect(() => {
    now.current = { entries, groups }
  }, [entries, groups])
  return useCallback(
    (key: string, daemonId: string, sessionId: string) => {
      const { entries, groups } = now.current
      const search = parseListSearch(router.latestLocation.search)
      const own = groupOf(useListPrefs.getState().group) ?? DEFAULT_GROUP
      const entry = entries.find((e) => tabKeyOf(e) === key)
      const chip = entry && chipHolding(entry, groups, search.chip, belongingsOf(entries))
      followTab(key, search, own, chip)
      return navigate({
        to: '/d/$daemonId/s/$sessionId',
        params: { daemonId, sessionId },
        search: (kept) => ({ ...kept, ...EVERYTHING, group: own === 'project' ? undefined : ('project' as const), chip }),
      })
    },
    [navigate, router],
  )
}
