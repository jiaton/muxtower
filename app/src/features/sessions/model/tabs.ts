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

/** The session an address of the app is at, by its path: the one on its way, while its page is not drawn yet. */
export function sessionAt(path: string): { daemonId: string; sessionId: string } | undefined {
  const at = /^\/d\/([^/]+)\/s\/([^/]+)/.exec(path)
  return at ? { daemonId: decodeURIComponent(at[1]!), sessionId: decodeURIComponent(at[2]!) } : undefined
}
export const keyAt = (path: string): string | undefined => {
  const at = sessionAt(path)
  return at && tabKey(at.daemonId, at.sessionId)
}

/** The `tabKey` of a session known by its row's key (`entryKey`), which has another name while its hub is away. */
export function placeKey(key: string | undefined): string | undefined {
  const at = key?.indexOf('/') ?? -1
  return key && at > 0 ? tabKey(key.slice(0, at), key.slice(at + 1)) : key
}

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

/** How many places are kept, those of sessions that have no tab now among them. */
const PLACES_KEPT = 300

/**
 * The order the tabs show in: `kept`, this browser's, then those it does not hold; several at once, so all of them at
 * first, by project as the list has them, then by name. What it holds that has no tab now (its hub away, hidden, or not
 * heard of here yet) keeps its place.
 */
export function orderTabs(kept: readonly string[], entries: SessionEntry[], projectOrder: readonly string[]): string[] {
  const held = new Set(kept)
  const added = [...tabsOf(entries)].filter(([key]) => !held.has(key))
  const { keyOf, kind, label } = placeGroups(added.map(([, e]) => e), belongingsOf(entries)) // prettier-ignore
  const places = orderPlaces([...new Set(keyOf.values())], (k) => kind.get(k)!, (k) => label.get(k)!, projectOrder) // prettier-ignore
  const place = (e: SessionEntry) => places.indexOf(keyOf.get(e.key)!)
  added.sort(([, a], [, b]) => place(a) - place(b) || a.session.name.localeCompare(b.session.name) || a.key.localeCompare(b.key))
  const order = [...kept, ...added.map(([key]) => key)]
  const tabs = tabsOf(entries)
  let over = order.length - PLACES_KEPT
  return order.filter((key) => tabs.has(key) || over-- <= 0) // the oldest go first, never one that has a tab
}

/** What a window last heard of each session: it has a tab, is pinned without one (hidden), or is not pinned. */
export type Heard = ReadonlyMap<string, 'tab' | 'pinned' | 'not'>

/** `before`, brought up to date; a session not listed now stays as it was last heard of. */
export function hear(before: Heard, entries: SessionEntry[]): Heard {
  const tabs = tabsOf(entries)
  const now = entries
    .filter((e) => !e.daemon.via)
    .map((e) => [tabKeyOf(e), tabs.has(tabKeyOf(e)) ? 'tab' : e.session.pinned ? 'pinned' : 'not'] as const)
  return new Map([...before, ...now])
}

/**
 * The order to keep now that this window has heard `now` after `before`; null: as it is. Only by what changed for this
 * window itself (all it hears first counts): one no longer pinned gives its place up, a new tab goes to the end. A window
 * that has yet to hear of a pin, or missed it, leaves alone what another wrote for it: else the two would write in turn
 * without an end.
 */
export function orderToKeep(
  kept: readonly string[],
  before: Heard,
  now: Heard,
  entries: SessionEntry[],
  projectOrder: readonly string[],
): string[] | null {
  const became = (key: string, what: 'tab' | 'not') => now.get(key) === what && before.get(key) !== what
  const left = kept.filter((key) => !became(key, 'not'))
  const added = [...now.keys()].some((key) => became(key, 'tab') && !kept.includes(key))
  return added || left.length < kept.length ? orderTabs(left, entries, projectOrder) : null
}

/** Where a tab's session belongs: in full; and `detail`, in as few of its last parts as tell them apart, only where tabs of
 *  other places show the same name. */
export interface TabPlace {
  full: string
  detail?: string
}

export function tabPlaces(tabs: Tabs, entries: SessionEntry[]): Map<string, TabPlace> {
  const places = belongingsOf(entries)
  const byName = new Map<string, Set<string>>()
  const at = [...tabs].map(([key, entry]) => {
    const [name, full] = [entry.session.name, places(entry).name]
    byName.set(name, (byName.get(name) ?? new Set()).add(full))
    return { key, name, full }
  })
  const short = new Map([...byName].filter(([, fulls]) => fulls.size > 1).map(([name, fulls]) => [name, shortFolderNames([...fulls])]))
  return new Map(at.map(({ key, name, full }) => [key, { full, detail: short.get(name)?.get(full) }]))
}
