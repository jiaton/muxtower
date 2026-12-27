/**
 * The session tabs: the pinned sessions, over the open one. Which sessions have a tab is the hub's word alone
 * (`session.pinned`), the same on every device; only their order is this browser's own.
 */
import { hubPlace } from '@/lib/daemons/fallback'
import { belongingsOf } from './belongs'
import { entryKey, isAssistant, placeOf, shortFolderNames, type SessionEntry } from './facets'
import { orderPlaces } from './project-order'
import { placeGroups } from './query'

/** The one identity of a session's tab: its place on its hub, also while the hub is away and the app reaches the session's
 *  computer directly. */
export function tabKey(daemonId: string, sessionId: string): string {
  const place = hubPlace(daemonId, sessionId)
  return entryKey(place.daemonId, place.sessionId)
}
export const tabKeyOf = ({ daemon, session }: SessionEntry) => tabKey(daemon.id, session.id)

/** The sessions that have a tab, by `tabKey`: the pinned ones, the assistant and those set aside (hidden, archived,
 *  interrupted) left out, as the list of all sessions leaves them out of its pinned ones. A hub's word alone, its last one
 *  while it is away: a computer reached directly keeps marks of its own, not the hub's. */
export type Tabs = ReadonlyMap<string, SessionEntry>
export const tabsOf = (entries: SessionEntry[]): Tabs =>
  new Map(
    entries
      .filter((e) => e.session.pinned && !e.daemon.via && !isAssistant(e.session) && placeOf(e.session) === 'listed')
      .map((e) => [tabKeyOf(e), e]),
  )

/** How many places are kept, those of sessions no longer listed among them. */
const PLACES_KEPT = 300

/**
 * The tabs' order (`kept`, this browser's) brought up to date: one no longer pinned gives its place up, one it does not
 * hold yet goes to the end; several at once, so all of them at first, by project as the list has them, then by name. A
 * session not listed now (its hub or computer away) keeps its place. Only a hub's word takes one away: a computer reached
 * directly does not know what is pinned.
 */
export function orderTabs(kept: readonly string[], entries: SessionEntry[], projectOrder: readonly string[]): string[] {
  const gone = new Set(entries.filter((e) => !e.session.pinned && !e.daemon.via).map(tabKeyOf))
  const held = new Set(kept)
  const added = [...tabsOf(entries)].filter(([key]) => !held.has(key))
  const { keyOf, kind, label } = placeGroups(added.map(([, e]) => e), belongingsOf(entries)) // prettier-ignore
  const places = orderPlaces([...new Set(keyOf.values())], (k) => kind.get(k)!, (k) => label.get(k)!, projectOrder) // prettier-ignore
  const place = (e: SessionEntry) => places.indexOf(keyOf.get(e.key)!)
  added.sort(([, a], [, b]) => place(a) - place(b) || a.session.name.localeCompare(b.session.name) || a.key.localeCompare(b.key))
  return [...kept.filter((key) => !gone.has(key)), ...added.map(([key]) => key)].slice(-PLACES_KEPT)
}

/** Where a tab's session belongs: in full, and in as few of its last parts as tell the tabs' places apart. */
export interface TabPlace {
  full: string
  short: string
  /** Null: a folder, or no place of its own; it has no colour. */
  project: string | null
}

export function tabPlaces(tabs: Tabs, entries: SessionEntry[]): Map<string, TabPlace> {
  const places = belongingsOf(entries)
  const at = [...tabs].map(([key, entry]) => ({ key, place: places(entry) }))
  const short = shortFolderNames([...new Set(at.map(({ place }) => place.name))])
  return new Map(
    at.map(({ key, place: { kind, name } }) => [key, { full: name, short: short.get(name)!, project: kind === 'project' ? name : null }]),
  )
}
