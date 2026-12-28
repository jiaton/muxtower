import { describe, expect, it } from 'vitest'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { belongingsOf } from './belongs'
import type { ChipGroup } from './chip-groups'
import type { SessionEntry } from './facets'
import { chipHolding, listGoesTo, type Way } from './going'

const daemon = { id: 'home', url: 'http://home', name: 'home', token: 't' } as SessionEntry['daemon']
const entry = (id: string, project: string, over: Partial<Session> = {}): SessionEntry => ({
  key: `home/${id}`,
  daemon,
  session: wholeSession({ id, name: id, cwd: `/home/me/${project}`, project, project_source: 'set', state: 'idle', ...over }),
})
const LEAF = entry('leaf', 'garden')
const OVEN = entry('oven', 'kitchen')
const ALONE = entry('alone', 'attic')
const group = (id: string, ...projects: string[]): ChipGroup => ({ id, name: id, projects, sessions: [], roles: [] })
/** The leaf is in three, the oven in one, alone in none. */
const GROUPS = [group('kitchen', 'kitchen'), group('first', 'garden'), group('second', 'garden'), group('third', 'garden')]
const places = belongingsOf([LEAF, OVEN, ALONE])

const STAYS = 'stays'
const goes = (e: SessionEntry, way: Way, now: { chosen?: string; lookedAt?: string; open?: boolean; groups?: ChipGroup[] }) => {
  const to = listGoesTo(e, way, { groups: GROUPS, places, ...now })
  return to ? (to.chip ?? 'All') : STAYS
}

describe('the group the list goes to with a session', () => {
  it.each<[string, SessionEntry, string | undefined, string | undefined, Record<Exclude<Way, 'start'>, string>]>([
    // what, the session, the group chosen, the one it was last looked at in: by its tab, a link to it, as a new one
    ['the chosen group holds it', LEAF, 'second', 'third', { pin: 'second', link: STAYS, new: STAYS }],
    ['another is chosen, it was last looked at in one', LEAF, 'kitchen', 'third', { pin: 'third', link: 'third', new: 'third' }],
    ['another is chosen, never looked at', LEAF, 'kitchen', undefined, { pin: 'first', link: 'first', new: 'first' }],
    ['another is chosen, no group holds it', ALONE, 'kitchen', undefined, { pin: 'All', link: 'All', new: STAYS }],
    ['All, last looked at in one', LEAF, undefined, 'third', { pin: 'third', link: STAYS, new: STAYS }],
    ['All, never looked at', LEAF, undefined, undefined, { pin: 'first', link: STAYS, new: STAYS }],
    ['All, no group holds it', ALONE, undefined, undefined, { pin: 'All', link: STAYS, new: STAYS }],
    ['the chosen group is deleted: All is what shows', LEAF, 'gone', undefined, { pin: 'first', link: STAYS, new: STAYS }],
    ['last looked at in a group since deleted', LEAF, 'kitchen', 'gone', { pin: 'first', link: 'first', new: 'first' }],
    ['last looked at in a group that holds it no more', OVEN, 'first', 'second', { pin: 'kitchen', link: 'kitchen', new: 'kitchen' }],
  ])('%s', (_, e, chosen, lookedAt, by) => {
    for (const way of ['pin', 'link', 'new'] as const) expect(goes(e, way, { chosen, lookedAt }), way).toBe(by[way])
  })

  it('no groups made: a project’s own chip stays while it holds the session', () => {
    const now = { groups: [], chosen: 'p:garden' }
    for (const way of ['pin', 'link', 'new'] as const) expect(goes(LEAF, way, now), way).toBe(way === 'pin' ? 'p:garden' : STAYS)
    expect(goes(OVEN, 'pin', now)).toBe('All')
    expect(goes(OVEN, 'link', now)).toBe('All')
    expect(goes(OVEN, 'new', now)).toBe(STAYS)
  })

  it('the session already open moves the list by its tab alone', () => {
    const now = { chosen: 'kitchen', open: true }
    expect(goes(LEAF, 'pin', now)).toBe('first')
    expect(goes(LEAF, 'link', now)).toBe(STAYS)
  })

  it.each([
    ['archived', { archived_at: '2026-01-02T03:04:05Z' }],
    ['hidden', { hidden: true }],
  ] as [string, Partial<Session>][])('%s, it is in none of the lists a group shows: they stay', (_, over) => {
    const away = entry('leaf', 'garden', over)
    expect(goes(away, 'link', { chosen: 'kitchen' })).toBe(STAYS)
  })

  it('the concierge, in the list of every group: it moves the list by its tab alone, whichever group holds it', () => {
    for (const e of [entry('desk', 'garden', { role: 'concierge' }), entry('desk', 'attic', { role: 'concierge' })]) {
      for (const way of ['link', 'new'] as const) expect(goes(e, way, { chosen: 'kitchen' }), way).toBe(STAYS)
      expect(goes(e, 'start', {})).toBe(STAYS)
    }
    expect(goes(entry('desk', 'garden', { role: 'concierge' }), 'pin', { chosen: 'kitchen' })).toBe('first')
    expect(goes(entry('desk', 'attic', { role: 'concierge' }), 'pin', { chosen: 'kitchen' })).toBe('All')
  })

  it('the app started by its notification: its group, as none was chosen; the address as it is where none holds it', () => {
    expect(goes(LEAF, 'start', { lookedAt: 'third' })).toBe('third')
    expect(goes(LEAF, 'start', { open: true })).toBe('first')
    expect(goes(ALONE, 'start', {})).toBe(STAYS)
    expect(goes(LEAF, 'start', { chosen: 'kitchen' })).toBe(STAYS)
    expect(goes(entry('leaf', 'garden', { hidden: true }), 'start', {})).toBe(STAYS)
  })

  it('with no group counted as chosen: last looked at in, else the first in the row, else none', () => {
    expect(chipHolding(LEAF, GROUPS, { lookedAt: 'third' }, places)).toBe('third')
    expect(chipHolding(LEAF, GROUPS, {}, places)).toBe('first')
    expect(chipHolding(ALONE, GROUPS, {}, places)).toBeUndefined()
  })
})
