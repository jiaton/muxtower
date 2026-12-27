import { useNavigate, useRouter } from '@tanstack/react-router'
import { useCallback } from 'react'
import { followTab } from '../follow-store'
import { groupOf, DEFAULT_GROUP } from '../model/query'
import { EVERYTHING, parseListSearch } from '../model/search'
import { useListPrefs } from '../store'

/** Goes to a tab's session, and the list with it: All sessions by project, at that session's project. A search, a filter
 *  or another grouping is put aside (`ListAside` brings it back). The same function at each draw. */
export function useChooseTab() {
  const navigate = useNavigate()
  const router = useRouter()
  return useCallback(
    (key: string, daemonId: string, sessionId: string) => {
      const search = parseListSearch(router.latestLocation.search)
      const own = groupOf(useListPrefs.getState().group) ?? DEFAULT_GROUP
      followTab(key, search, (search.group ?? own) === 'project')
      return navigate({
        to: '/d/$daemonId/s/$sessionId',
        params: { daemonId, sessionId },
        search: (kept) => ({ ...kept, ...EVERYTHING, group: own === 'project' ? undefined : ('project' as const) }),
      })
    },
    [navigate, router],
  )
}
