import { describe, expect, it } from 'vitest'
import type { Trigger } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { session } from '../test/hub'
import { at, byEvents, outside, plan, run, timer } from '../test/timers'
import { bySession, countOf, entriesOf, hasActiveTimer, hasClock, needsOwner, ordered, setOffBy } from './order'

const hub = (id: string) => ({ id, name: id, url: `http://${id}.test`, token: 't' }) as Daemon
const ended = (why: 'done' | 'runs', hour: number) => plan({ next_at: null, ended: { at: at(hour).toISOString(), why } })
const entries = (...triggers: Trigger[]) => entriesOf([{ daemon: hub('d1'), triggers, timers: true }])

describe('what a session sets off elsewhere', () => {
  const events = (more: object) => ({ events: { sessions: [], project: null, on: ['finished' as const], ...more } })
  const all = entries(
    byEvents('tell-me', {}, events({ sessions: ['writer', 'keeper'] })),
    byEvents('mend-it', {}, events({ sessions: ['writer'], on: ['failed'] })),
    byEvents('whole-shop', {}, events({ project: 'acme/shop' })),
    byEvents('of-another', {}, events({ sessions: ['keeper'] })),
    byEvents('its-own', { session_id: 'writer' }, events({ project: 'acme/shop' })),
    byEvents('over', {}, { ...events({ sessions: ['writer'] }), ...ended('runs', 9) }),
    byEvents('no-thanks', { approval: { state: 'rejected' } }, events({ sessions: ['writer'] })),
    timer('by-the-clock'),
    outside('from-outside'),
  )
  const names = (...args: Parameters<typeof setOffBy>) =>
    setOffBy(...args).map((g) => [g.on.join(), ...g.entries.map((e) => e.trigger.name)])

  it('those that name it, or any of its project, by what it does', () => {
    expect(names(all, 'd1', session('writer'))).toEqual([['failed', 'mend-it'], ['finished', 'tell-me', 'whole-shop']]) // prettier-ignore
    expect(names(all, 'd2', session('writer'))).toEqual([]) // another hub's session
  })

  it('a project by its name as the hub compares it', () => {
    const of = entries(byEvents('whole-shop', {}, events({ project: 'The  Shop' })))
    expect(names(of, 'd1', session('writer', { project: 'the shop' }))).toEqual([['finished', 'whole-shop']])
    expect(names(of, 'd1', session('writer', { project: 'theshop' }))).toEqual([])
    expect(names(of, 'd1', session('writer', { project: null }))).toEqual([])
  })

  it('the Concierge is none of its project’s, and still one that is named', () => {
    expect(names(all, 'd1', session('writer', { role: 'concierge' }))).toEqual([['failed', 'mend-it'], ['finished', 'tell-me']]) // prettier-ignore
  })

  it('a hidden one is none of its project’s, and still one that is named', () => {
    expect(names(all, 'd1', session('writer', { hidden: true }))).toEqual([['failed', 'mend-it'], ['finished', 'tell-me']]) // prettier-ignore
  })
})

describe('the page’s order', () => {
  it('what needs the owner, then by next time, from outside, paused; ended apart, the newest first', () => {
    const { open, ended: over } = ordered(
      entries(
        timer('old', { plan: ended('runs', 9) }),
        timer('by-hand', { enabled: false, paused_by: 'owner', plan: plan({ next_at: null }) }),
        outside('price-alert'),
        outside('no-thanks', { approval: { state: 'rejected' } }),
        timer('later', { plan: plan({ next_at: at(17).toISOString() }) }),
        timer('soon'),
        timer('at-work', { plan: plan({ next_at: at(18).toISOString() }), run: run(3, at(14, 10), { state: 'going', result: null }) }),
        timer('failing', { enabled: false, paused_by: 'failures', needs_owner: 'failures' }),
        outside('asking', { approval: { state: 'pending' }, needs_owner: 'approval' }),
        timer('newer', { enabled: false, plan: ended('done', 12) }),
      ),
    )
    expect(open.map((e) => e.trigger.name)).toEqual([
      'asking', 'failing', 'at-work', 'soon', 'later', 'price-alert', 'by-hand', 'no-thanks',
    ]) // prettier-ignore
    expect(over.map((e) => e.trigger.name)).toEqual(['newer', 'old'])
  })

  it('a hub and its own node, both paired, list one trigger once; the same id on another hub is another trigger', () => {
    const t = timer('a')
    const other = timer('a', { created_at: at(8).toISOString() })
    const found = entriesOf([
      { daemon: hub('d1'), triggers: [t], timers: true },
      { daemon: hub('node'), triggers: [{ ...t, session_id: null }], timers: true },
      { daemon: hub('d2'), triggers: [other], timers: false },
    ])
    expect(found.map((e) => [e.key, e.timers])).toEqual([['d1/a', true], ['d2/a', false]]) // prettier-ignore
  })
})

describe('what needs the owner', () => {
  it('by the hub’s word, or a pending approval; never one that ended, was rejected or paused by hand', () => {
    expect(needsOwner(outside('a', { needs_owner: 'approval', approval: { state: 'pending' } }))).toBe(true)
    expect(needsOwner(outside('a', { approval: { state: 'pending' } }))).toBe(true)
    expect(needsOwner(timer('a', { needs_owner: 'failures', enabled: false }))).toBe(true)
    expect(needsOwner(timer('a', { needs_owner: 'mode', enabled: false }))).toBe(true)
    expect(needsOwner(timer('a', { approval: { state: 'not_needed' } }))).toBe(false)
    expect(needsOwner(outside('a', { approval: { state: 'rejected' } }))).toBe(false)
    expect(needsOwner(timer('a', { approval: { state: 'rejected' }, needs_owner: 'failures' }))).toBe(false)
    expect(needsOwner(timer('a', { enabled: false, paused_by: 'owner' }))).toBe(false)
    expect(needsOwner(timer('a', { needs_owner: 'failures', plan: ended('done', 9) }))).toBe(false)
  })
})

it.each(['failures', 'mode'] as const)('a session keeps its clock for a timer that paused itself: %s', (why) => {
  expect(hasClock(entries(timer('a', { enabled: false, paused_by: why, needs_owner: why })))).toBe(true)
})

describe('the triggers aimed at a session', () => {
  it('by the hub’s session id, each hub’s apart; ended ones are not counted', () => {
    const all = entriesOf([
      { daemon: hub('d1'), triggers: [timer('a'), outside('b', { enabled: false }), timer('c', { plan: ended('done', 9) }), timer('d', { session_id: null, no_session: 'nobody' })], timers: true },
      { daemon: hub('d2'), triggers: [timer('e')], timers: true },
    ]) // prettier-ignore
    const index = bySession(all)
    expect(index.get('d1/builder')!.map((e) => e.trigger.name)).toEqual(['a', 'b', 'c'])
    expect(countOf(index.get('d1/builder'))).toBe(2)
    expect(index.get('d2/builder')!.map((e) => e.trigger.name)).toEqual(['e'])
    expect(countOf(undefined)).toBe(0)
  })

  it('has an active timer: not one from outside, paused or ended', () => {
    expect(hasActiveTimer(entries(timer('a')))).toBe(true)
    expect(hasActiveTimer(entries(outside('a'), timer('b', { enabled: false }), timer('c', { plan: ended('done', 9) })))).toBe(false)
    expect(hasActiveTimer(undefined)).toBe(false)
    // A rejected timer (an older hub's card can do that) never goes off: no clock, and not in the menu's number.
    const rejected = entries(timer('a', { approval: { state: 'rejected' } }))
    expect([hasActiveTimer(rejected), countOf(rejected)]).toEqual([false, 0])
    // One whose schedule the hub cannot read counts as a paused one.
    const unread = entries(timer('a', { enabled: false, plan: plan({ when: null, next_at: null }) }))
    expect([hasActiveTimer(unread), countOf(unread), needsOwner(unread[0]!.trigger)]).toEqual([false, 1, false])
  })
})
