import { useNavigate, useRouter } from '@tanstack/react-router'
import { useCallback, useLayoutEffect, useRef } from 'react'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { followTab, stayHere } from '../follow-store'
import { belongingsOf } from '../model/belongs'
import type { ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { useLookedAt } from '../looked-at-store'
import { listGoesTo } from '../model/going'
import { groupOf, DEFAULT_GROUP } from '../model/query'
import { EVERYTHING, narrowsChip, parseListSearch } from '../model/search'
import { tabKeyOf } from '../model/tabs'
import { useListPrefs } from '../store'
import { useTabRoom } from '../tabs-room'

/** How a tab is chosen, where that is not by a tap on it. */
export interface Choice {
  /** In place of the page shown: no step of its own for Back. */
  replace?: boolean
}

/** Goes to a tab's session, and the list with it, in one step: to the group of projects it is shown under (`listGoesTo`),
 *  or All sessions, by project, at that session's project. A search, a filter or another grouping is put aside (`ListAside`
 *  brings it back); where there is no room for tabs (a phone, a foldable folded), a list with one stays as it is. The same
 *  function at each draw: it reads the sessions and groups when it is called. */
export function useChooseTab(entries: SessionEntry[], groups: ChipGroup[]) {
  const navigate = useNavigate()
  const router = useRouter()
  const room = useTabRoom()
  const beside = useMediaQuery(SPLIT_QUERY)
  const now = useRef({ entries, groups, room, beside })
  useLayoutEffect(() => {
    now.current = { entries, groups, room, beside }
  }, [entries, groups, room, beside])
  return useCallback(
    (key: string, { replace = false }: Choice = {}) => {
      const { entries, groups, room, beside } = now.current
      const entry = entries.find((e) => tabKeyOf(e) === key)
      if (!entry) return
      const to = { to: '/d/$daemonId/s/$sessionId', params: { daemonId: entry.daemon.id, sessionId: entry.session.id }, replace } as const
      const search = parseListSearch(router.latestLocation.search)
      const own = groupOf(useListPrefs.getState().group) ?? DEFAULT_GROUP
      const narrowed = narrowsChip(search) || (search.group ?? own) !== 'project'
      if (!room && narrowed) return void navigate({ ...to, search: true })
      const { chip } = listGoesTo(entry, 'pin', {
        chosen: search.chip,
        lookedAt: useLookedAt.getState().chips[key],
        groups,
        places: belongingsOf(entries),
      })
      // The list, a page of its own or in its shut drawer, shows the same after as before: left where it was, as by a row.
      if (!beside && !narrowed && chip === search.chip) {
        stayHere()
        return void navigate({ ...to, search: true })
      }
      followTab(key, search, own, chip)
      void navigate({
        ...to,
        search: (kept) => ({ ...kept, ...EVERYTHING, group: own === 'project' ? undefined : ('project' as const), chip }),
      })
    },
    [navigate, router],
  )
}
