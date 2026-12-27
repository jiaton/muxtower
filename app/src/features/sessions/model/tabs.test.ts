import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import type { SessionEntry } from './facets'
import { orderTabs, tabKey, tabPlaces, tabsOf } from './tabs'

const hub = { id: 'hub', name: 'hub' } as Daemon
/** The laptop, reached directly while its hub is away. */
const direct = { id: 'hub~laptop', name: 'laptop', via: 'hub', node: 'laptop' } as Daemon

const entry = (id: string, project: string | null, over: Partial<Session> = {}, daemon = hub): SessionEntry => ({
  key: `${daemon.id}/${id}`,
  daemon,
  session: {
    id, name: id, state: 'idle', pinned: true, cwd: project ? `/home/me/${project}` : '/home/me',
    ...(project ? { project, project_source: 'set' } : {}), ...over,
  } as Session,
}) // prettier-ignore

const keys = (entries: SessionEntry[]) => [...tabsOf(entries).keys()]

describe('which sessions have a tab', () => {
  it('the pinned ones, not the assistant nor any set aside', () => {
    const entries = [
      entry('a', 'web'),
      entry('b', 'web', { pinned: false }),
      entry('assistant', null, { role: 'concierge' }),
      entry('hidden', 'web', { hidden: true }),
      entry('archived', 'web', { archived_at: '2026-10-26T10:00:00Z' }),
      entry('cut', 'web', { interrupted_at: '2026-10-26T10:00:00Z' }),
    ]
    expect(keys(entries)).toEqual(['hub/a'])
  })

  it('one tab for a session its hub and its computer both list: the hub’s, whatever the computer has pinned', () => {
    const at = entry('laptop~a', 'web')
    for (const own of [true, false]) {
      const tabs = tabsOf([at, entry('a', 'web', { pinned: own }, direct)])
      expect([...tabs]).toEqual([['hub/laptop~a', at]])
    }
    expect(keys([entry('laptop~a', 'web', { pinned: false }), entry('a', 'web', {}, direct)])).toEqual([])
    expect(tabKey('hub~laptop', 'a')).toBe(tabKey('hub', 'laptop~a'))
  })
})

describe('their order', () => {
  const a = entry('a', 'web')
  const b = entry('b', 'api')
  const c = entry('c', 'web')
  const unpinned = (e: SessionEntry): SessionEntry => ({ ...e, session: { ...e.session, pinned: false } })

  it('at first by project as the owner has them, then by name', () => {
    const all = [entry('z', null), c, b, a, entry('d', 'docs')]
    expect(orderTabs([], all, ['web'])).toEqual(['hub/a', 'hub/c', 'hub/b', 'hub/d', 'hub/z'])
  })

  it('a session pinned since goes to the end, whatever its project', () => {
    expect(orderTabs(['hub/c', 'hub/b'], [a, b, c], ['web'])).toEqual(['hub/c', 'hub/b', 'hub/a'])
  })

  it('one unpinned gives its place up, and pinned again is at the end', () => {
    const kept = orderTabs(['hub/a', 'hub/b', 'hub/c'], [unpinned(a), b, c], [])
    expect(kept).toEqual(['hub/b', 'hub/c'])
    expect(orderTabs(kept, [a, b, c], [])).toEqual(['hub/b', 'hub/c', 'hub/a'])
  })

  it('one not listed for a while keeps its place, and so does a hidden one', () => {
    const kept = ['hub/a', 'hub/b', 'hub/c']
    expect(orderTabs(kept, [a, c], [])).toEqual(kept)
    expect(orderTabs(kept, [], [])).toEqual(kept)
    expect(orderTabs(kept, [a, entry('b', 'api', { hidden: true }), c], [])).toEqual(kept)
  })

  it('a computer reached directly, which knows no pins, takes no place away', () => {
    expect(orderTabs(['hub/laptop~a', 'hub/b'], [entry('a', 'web', { pinned: false }, direct)], [])).toEqual(['hub/laptop~a', 'hub/b'])
  })

  it('keeps no more places than it needs: the oldest go first', () => {
    const many = Array.from({ length: 400 }, (_, i) => `hub/gone-${i}`)
    const kept = orderTabs(many, [a], [])
    expect(kept).toHaveLength(300)
    expect(kept.slice(-2)).toEqual(['hub/gone-399', 'hub/a'])
  })
})

it('names a tab’s project in as few of its last parts as tell the tabs’ projects apart', () => {
  const places = (entries: SessionEntry[]) => [...tabPlaces(tabsOf(entries), entries).values()]
  expect(places([entry('a', 'acme/web'), entry('b', 'acme/api'), entry('c', null)])).toEqual([
    { full: 'acme/web', short: 'web', project: 'acme/web' },
    { full: 'acme/api', short: 'api', project: 'acme/api' },
    { full: 'Other', short: 'Other', project: null },
  ])
  expect(places([entry('a', 'acme/web'), entry('b', 'beta/web')]).map((p) => p.short)).toEqual(['acme/web', 'beta/web'])
  // One that has no tab makes no name longer.
  expect(places([entry('a', 'acme/web'), entry('b', 'beta/web', { pinned: false })]).map((p) => p.short)).toEqual(['web'])
})
