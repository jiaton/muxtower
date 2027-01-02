/** "A session…" in the form: whose turns set a trigger off, and by what. */
import { listingOf } from '@/lib/api/listing'
import type { Session, SessionEvent, Trigger } from '@/lib/api/types'

export const HAPPENS: readonly SessionEvent[] = ['finished', 'needs_owner', 'failed']

export interface Watched {
  /** by id, in the order they were picked; '' for a row where none is picked yet */
  sessions: string[]
  /** any session of this project, new ones too; then `sessions` does not count */
  project: string | null
  on: SessionEvent[]
}

export const NOTHING_WATCHED: Watched = { sessions: [''], project: null, on: ['finished'] }

export interface WatchGroup {
  project: string
  sessions: { id: string; name: string }[]
}

/** The live sessions to pick from, by project, those without one last. */
export function watchable(sessions: readonly Session[]): WatchGroup[] {
  const groups = new Map<string, WatchGroup['sessions']>()
  for (const s of sessions) {
    if (listingOf(s) === 'archived') continue
    const project = s.project ?? ''
    groups.set(project, [...(groups.get(project) ?? []), { id: s.id, name: s.name }])
  }
  return [...groups].sort(([a], [b]) => (a ? (b ? a.localeCompare(b) : -1) : 1)).map(([project, own]) => ({ project, sessions: own }))
}

/** Switched on or off, always said in one order. */
export const toggled = (on: readonly SessionEvent[], one: SessionEvent): SessionEvent[] =>
  HAPPENS.filter((h) => (h === one ? !on.includes(h) : on.includes(h)))

/** The sessions picked, without the rows still empty. */
export const picked = (w: Watched) => w.sessions.filter(Boolean)

/** One that is named and cannot be picked now: the name it had last ('' where nobody says it), and whether it is gone. */
export interface Unseen {
  name: string
  gone: boolean
}

/** Of those named, the ones that are not there to pick, by id. A plan keeps them: what the owner approved does not become
 *  another by itself. Gone is an archived one, one the hub says is, and one picked in this form (`was`: the trigger as it was
 *  opened) that has left the list since. Not in the list is not gone by itself: its computer may be away. The hub says it of
 *  the first few only, so of one it left out nothing is said, nor of any while the list has not come (`sessions` is empty). */
export function unseenOf(w: Watched, sessions: readonly Session[], was?: Pick<Trigger, 'plan' | 'watched'>): Map<string, Unseen> {
  const unseen = new Map<string, Unseen>()
  if (w.project !== null) return unseen
  const { count = 0, first = [] } = was?.watched ?? {}
  for (const id of picked(w)) {
    const there = sessions.find((s) => s.id === id)
    if (there) {
      if (listingOf(there) === 'archived') unseen.set(id, { name: there.name, gone: true })
      continue
    }
    const said = first.find((s) => s.session_id === id)
    const leftOut = count > first.length && !!was?.plan?.events?.sessions?.includes(id)
    unseen.set(id, { name: said?.name ?? '', gone: said ? said.gone : sessions.length > 0 && !leftOut })
  }
  return unseen
}

/** So many sessions can be named one by one; more are a project's. */
export const MOST_WATCHED = 50

/** What is missing, said for the field it is about. */
export function watchProblems(w: Watched): { watched?: string; on?: string } {
  return {
    ...(w.project === null && !picked(w).length ? { watched: 'Choose a session.' } : {}),
    ...(w.on.length ? {} : { on: 'Pick what happens.' }),
  }
}
