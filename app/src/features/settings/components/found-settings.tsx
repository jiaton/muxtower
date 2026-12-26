import { useLayoutEffect, useMemo } from 'react'
import { search } from '../model/search'
import { SETTINGS_SLIDE } from '../model/slide'
import { useSearchEntries } from '../model/use-search-entries'
import { useSettingsPage } from '../model/use-settings-page'
import { destination } from './settings-search'

/** A setting found from outside Settings: what it is called, where it is, and the navigation that lands on it. */
export interface FoundSetting {
  id: string
  label: string
  where: string
  to: ReturnType<typeof destination> & { viewTransition: typeof SETTINGS_SLIDE }
}

/**
 * Settings' own search for another page (⌘K): says what `query` finds, the best `max`, and draws nothing. Loaded and
 * mounted only while there is a query, as it reads the hub's settings and brings the whole page's code. Nothing is
 * found until the hub has answered, so the list does not come in halves.
 */
export default function FoundSettings({ query, max, onFound }: { query: string; max: number; onFound: (found: FoundSetting[]) => void }) {
  const { hub, listed, categories } = useSettingsPage()
  const entries = useSearchEntries(categories)
  const waiting = hub !== undefined && listed.isPending
  const found = useMemo(
    () =>
      (waiting ? [] : search(entries, query, max)).map((e): FoundSetting => ({
        id: `${e.category}:${e.target.kind === 'row' ? e.target.key : e.target.id}`,
        label: e.label,
        where: e.where,
        to: { ...destination(e), viewTransition: SETTINGS_SLIDE },
      })),
    [waiting, entries, query, max],
  )
  // Before the page is painted: never a list for the query before.
  useLayoutEffect(() => onFound(found), [found, onFound])
  useLayoutEffect(() => () => onFound([]), [onFound])
  return null
}
