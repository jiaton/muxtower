import { useNavigate, useRouter } from '@tanstack/react-router'
import { useCallback, useLayoutEffect, useRef } from 'react'
import { followTab } from '../follow-store'
import { useLookedAt } from '../looked-at-store'
import { belongingsOf } from '../model/belongs'
import type { ChipGroup } from '../model/chip-groups'
import type { SessionEntry } from '../model/facets'
import { listGoesTo } from '../model/going'
import { groupOf, DEFAULT_GROUP } from '../model/query'
import { moreThanChip, parseListSearch, searchAt } from '../model/search'
import { keyAt, tabKey, tabKeyOf } from '../model/tabs'
import { useListMemory, useListPrefs } from '../store'
import { useTabRoom } from '../tabs-room'

/** Opens a session from outside the list: a notification, the search, or as it is made (`made`: the session, in no list yet;
 *  one that no group holds leaves the list as it is: its project may still come). The list goes with it only from a group that does not
 *  hold it (`listGoesTo`), a search or filter put aside as by a tab; where there is no room for tabs (a phone, a foldable
 *  folded), a list with one stays as it is. A session not known here, or groups not known yet (null): the list as it was.
 *  From a page without the list, by what it last showed. `start`: the open one, whose notification started the app, in place;
 *  nothing at all where the list does not go. The same function at each draw. */
export function useOpenSession(entries: SessionEntry[], groups: ChipGroup[] | null) {
  const navigate = useNavigate()
  const router = useRouter()
  const room = useTabRoom()
  const now = useRef({ entries, groups, room })
  useLayoutEffect(() => {
    now.current = { entries, groups, room }
  }, [entries, groups, room])
  return useCallback(
    (daemonId: string, sessionId: string, how?: SessionEntry | 'start') => {
      const start = how === 'start'
      const made = start ? undefined : how
      const { entries, groups, room } = now.current
      const key = tabKey(daemonId, sessionId)
      const entry = made ?? entries.find((e) => tabKeyOf(e) === key)
      const { pathname, search: shown } = router.latestLocation
      const search = pathname === '/' || pathname.startsWith('/d/') ? parseListSearch(shown) : useListMemory.getState().lastSearch
      const own = groupOf(useListPrefs.getState().group) ?? DEFAULT_GROUP
      const goes =
        entry && groups && (room || !moreThanChip(search, own))
          ? listGoesTo(entry, start ? 'start' : made ? 'new' : 'link', {
              chosen: search.chip,
              lookedAt: useLookedAt.getState().chips[key],
              open: keyAt(pathname) === key,
              groups,
              places: belongingsOf(entries),
            })
          : null
      if (start && !goes) return
      if (goes) followTab(key, search, own, goes.chip)
      const to = { to: '/d/$daemonId/s/$sessionId', params: { daemonId, sessionId }, replace: start } as const
      void navigate({ ...to, search: goes ? searchAt(goes.chip, own) : search })
    },
    [navigate, router],
  )
}
