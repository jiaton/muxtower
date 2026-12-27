import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import type { SessionEntry } from './facets'
import { hear, orderTabs, orderToKeep, tabKey, tabPlaces, tabsOf } from './tabs'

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

  /** A window that hears these lists one after another, the order kept by all windows given and returned. */
  function window() {
    let heard = new Map() as ReturnType<typeof hear>
    return (kept: string[], entries: SessionEntry[]) => {
      const before = heard
      heard = hear(before, entries)
      return orderToKeep(kept, before, heard, entries, [])
    }
  }

  it('one unpinned gives its place up, and pinned again is at the end', () => {
    const hears = window()
    expect(hears(['hub/a', 'hub/b', 'hub/c'], [a, b, c])).toBeNull()
    expect(hears(['hub/a', 'hub/b', 'hub/c'], [unpinned(a), b, c])).toEqual(['hub/b', 'hub/c'])
    expect(hears(['hub/b', 'hub/c'], [a, b, c])).toEqual(['hub/b', 'hub/c', 'hub/a'])
  })

  it('and so does one unpinned while no window was open', () => {
    expect(window()(['hub/a', 'hub/b'], [unpinned(a), b])).toEqual(['hub/b'])
  })

  it('one not listed for a while keeps its place, and so does a hidden one', () => {
    const kept = ['hub/a', 'hub/b', 'hub/c']
    const hears = window()
    for (const entries of [[a, b, c], [a, c], [], [a, entry('b', 'api', { hidden: true }), c], [a, b, c]]) {
      expect(hears(kept, entries)).toBeNull()
      expect(orderTabs(kept, entries, [])).toEqual(kept)
    }
  })

  it('one hidden when it was pinned goes to the end once it is shown', () => {
    const hears = window()
    expect(hears(['hub/b'], [entry('a', 'web', { hidden: true }), b])).toBeNull()
    expect(hears(['hub/b'], [a, b])).toEqual(['hub/b', 'hub/a'])
  })

  it('a computer reached directly, which knows no pins, takes no place away', () => {
    expect(window()(['hub/laptop~a', 'hub/b'], [entry('a', 'web', { pinned: false }, direct)])).toBeNull()
  })

  it('a window writes nothing for what another one wrote, however long their lists disagree', () => {
    const [one, two] = [window(), window()]
    const start = ['hub/b', 'hub/c']
    const [without, all] = [[unpinned(a), b, c], [a, b, c]] // prettier-ignore
    for (const hears of [one, two]) expect(hears(start, without)).toBeNull()
    const pinned = one(start, all)!
    expect(pinned).toEqual(['hub/b', 'hub/c', 'hub/a'])
    expect([two(pinned, without), one(pinned, all)]).toEqual([null, null])
    const dragged = ['hub/a', 'hub/b', 'hub/c']
    expect([two(dragged, without), two(dragged, all), one(dragged, all)]).toEqual([null, null, null])
    // And unpinned in the first, the second behind again: its tab is at the end there, and nothing is written.
    const left = one(dragged, without)!
    expect(left).toEqual(start)
    expect(two(left, all)).toBeNull()
    expect(two(left, without)).toBeNull()
  })

  it('keeps no more places than it needs: the oldest go first', () => {
    const many = Array.from({ length: 400 }, (_, i) => `hub/gone-${i}`)
    const kept = orderTabs(many, [a], [])
    expect(kept).toHaveLength(300)
    expect(kept.slice(-2)).toEqual(['hub/gone-399', 'hub/a'])
  })

  it('and never the place of one that has a tab, however old', () => {
    const many = Array.from({ length: 400 }, (_, i) => `hub/gone-${i}`)
    const kept = orderTabs(['hub/b', ...many, 'hub/a'], [a, b], [])
    expect(kept).toHaveLength(300)
    expect([kept[0], kept[1], kept.at(-1)]).toEqual(['hub/b', 'hub/gone-102', 'hub/a'])
  })
})

describe('a tab’s place', () => {
  const places = (...entries: SessionEntry[]) => [...tabPlaces(tabsOf(entries), entries).values()]
  const pm = { name: 'PM' }

  it('is known in full, and said beside the name only for tabs of one name in other places', () => {
    expect(places(entry('a', 'acme/web', pm), entry('b', 'acme/api', pm), entry('c', null, pm), entry('d', 'acme/web'))).toEqual([
      { full: 'acme/web', detail: 'web' },
      { full: 'acme/api', detail: 'api' },
      { full: 'Other', detail: 'Other' },
      { full: 'acme/web', detail: undefined },
    ])
  })

  it('is said in as few of its last parts as tell those tabs apart, whatever others there are', () => {
    const others = [entry('c', 'gamma/web'), entry('d', 'delta/api', { ...pm, pinned: false })]
    expect(places(entry('a', 'acme/web', pm), entry('b', 'beta/web', pm), ...others).map((p) => p.detail)).toEqual([
      'acme/web',
      'beta/web',
      undefined,
    ])
  })

  it('is not said where it tells nothing: one name, one project', () => {
    expect(places(entry('a', 'acme/web', pm), entry('b', 'acme/web', pm)).map((p) => p.detail)).toEqual([undefined, undefined])
  })
})
