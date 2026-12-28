/** Which group of projects the list goes to with a session that is opened: one rule for every way it is opened from outside
 *  the list. A row of the list has no part in it: it never moves the list. */
import type { Belongings } from './belongs'
import { chipMembers, inChip, type ChipGroup } from './chip-groups'
import { isAssistant, placeOf, type SessionEntry } from './facets'

/** How a session is opened: `pin`, by its tab or the swipe from tab to tab; `link`, by a notification or the search; `new`,
 *  as it is made; `start`, by the notification that started the app. */
export type Way = 'pin' | 'link' | 'new' | 'start'

/** The group a session is shown under: the one that counts as chosen (`chosen`; none may), if it holds it; else the one it
 *  was last looked at in (`lookedAt`), if there still is such a group and it holds it still; else the first in the row's
 *  order that does; none when no group does. A project's own chip (`p:`) counts only while there are no groups. */
export function chipHolding(
  entry: SessionEntry,
  groups: ChipGroup[],
  { chosen, lookedAt }: { chosen?: string; lookedAt?: string },
  places: Belongings,
): string | undefined {
  const holds = (id: string | undefined) => {
    const members = groups.length && id?.startsWith('p:') ? null : chipMembers(id, groups)
    return members !== null && inChip(entry, members, places)
  }
  return [chosen, lookedAt].find(holds) ?? groups.find((g) => holds(g.id))?.id
}

interface Now {
  /** The chip in the address. */
  chosen?: string
  lookedAt?: string
  /** The session is the one already open. */
  open?: boolean
  groups: ChipGroup[]
  places: Belongings
}

/** Where the list goes with a session: to a group, or to All sessions (no `chip`); null: it stays as it is (never for a
 *  pin). */
export function listGoesTo(entry: SessionEntry, way: 'pin', now: Now): { chip?: string }
export function listGoesTo(entry: SessionEntry, way: Way, now: Now): { chip?: string } | null
export function listGoesTo(entry: SessionEntry, way: Way, now: Now): { chip?: string } | null {
  const chip = chipHolding(entry, now.groups, now, now.places)
  if (way === 'pin') return { chip }
  if (isAssistant(entry.session)) return null // in the list of every group already (`filterEntries`)
  if (way === 'start') return chip && !now.chosen && placeOf(entry.session) === 'listed' ? { chip } : null
  const shown = chipMembers(now.chosen, now.groups)
  // All sessions, a chip that holds it, or a session no group shows (archived, hidden): nothing to go to.
  if (now.open || !shown || inChip(entry, shown, now.places) || placeOf(entry.session) !== 'listed') return null
  return chip === undefined && way === 'new' ? null : { chip } // no group holds a new one yet: its project may still come
}
