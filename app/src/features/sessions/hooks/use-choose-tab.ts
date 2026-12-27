import { useNavigate, useRouter } from '@tanstack/react-router'
import { useCallback, useLayoutEffect, useRef } from 'react'
import { followTab } from '../follow-store'
import { belongingsOf } from '../model/belongs'
import { chipHolding, type ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { groupOf, DEFAULT_GROUP } from '../model/query'
import { EVERYTHING, narrowsChip, parseListSearch } from '../model/search'
import { tabKeyOf } from '../model/tabs'
import { useListPrefs } from '../store'

/** How a tab is chosen, where that is not by a tap on it. */
export interface Choice {
  /** In place of the page shown: no step of its own for Back. */
  replace?: boolean
  /** A list with a search, a filter or another grouping stays as it is. */
  keepsNarrowed?: boolean
}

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
    (key: string, { replace = false, keepsNarrowed = false }: Choice = {}) => {
      const { entries, groups } = now.current
      const entry = entries.find((e) => tabKeyOf(e) === key)
      if (!entry) return
      const to = { to: '/d/$daemonId/s/$sessionId', params: { daemonId: entry.daemon.id, sessionId: entry.session.id }, replace } as const
      const search = parseListSearch(router.latestLocation.search)
      const own = groupOf(useListPrefs.getState().group) ?? DEFAULT_GROUP
      if (keepsNarrowed && (narrowsChip(search) || (search.group ?? own) !== 'project')) return void navigate({ ...to, search: true })
      const chip = chipHolding(entry, groups, search.chip, belongingsOf(entries))
      followTab(key, search, own, chip)
      void navigate({
        ...to,
        search: (kept) => ({ ...kept, ...EVERYTHING, group: own === 'project' ? undefined : ('project' as const), chip }),
      })
    },
    [navigate, router],
  )
}
