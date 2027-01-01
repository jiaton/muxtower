import { expect, it } from 'vitest'
import type { Session } from '@/hub/types'
import { TEXT_WIDTH } from '@/display/limits'
import { width } from '@/display/text'
import { initialNav } from '@/state/model'
import { appState, session } from '@/test/fixtures'
import { groupRows } from './group'
import { homeRows } from './home'
import { ROW_WIDTH } from './list'
import { layout, sessionView } from './session'

// A session at a usage limit its agent goes on from by itself, as the hub sends it.
const now = new Date(2026, 9, 18, 14, 20).getTime()
const iso = (day: number, hour: number, minute: number) => new Date(2026, 9, day, hour, minute).toISOString()
const at = iso(18, 15, 45)
const limited = (id: string, state: string | null, over: Partial<Session> = {}) =>
  session(id, {
    state: 'error',
    needs_attention: true,
    needs_you: state !== 'waits',
    updated_at: iso(18, 14, 15),
    pending: { state: 'error', tool_name: null, detail: 'Limit hit', recommended: null, error: { kind: 'usage_limit', since: at } },
    continues: state ? ({ state, by: 'agent', at, unseen: false, holds: false } as Session['continues']) : null,
    ...over,
  } as Partial<Session>)
const gone = { needs_attention: false, offline: true } // what the hub says of one whose computer is offline
const unseen = { state: 'over', by: 'agent', at, unseen: true, holds: true } as const
const asks = { needs_you: true, trigger_approvals: [{ id: 't1', name: 'check-ci', instruction: 'Look at the build' }] }

const inGroup = (...sessions: Session[]) => groupRows(appState(sessions), 'box', now).map((r) => r.text.replace(/\s+/g, ' ').trim())
const atHome = (...sessions: Session[]) => homeRows(appState(sessions), now).map((r) => r.text.replace(/\s+/g, ' ').trim())
const header = (s: Session) => sessionView(appState([s], { nav: initialNav() }), s.id, now).header.replace(/\s+/g, ' ')
const said = (s: Session) => layout(s, null, now).lines.join(' ')

it('while it waits: no mark, by its last activity in its group, when it goes on, and never "error"', () => {
  const plain = session('plain', { updated_at: iso(18, 14, 18) })
  expect(inGroup(limited('api', 'waits'), plain)).toEqual(['plain idle 2m', 'api limit 15:45 5m'])
  expect(atHome(limited('api', 'waits'))).toEqual(['@box 1'])
  expect(atHome(limited('helper', 'waits', { role: 'concierge' }))[0]).toBe('◆ helper limit 15:45 5m')
  expect(header(limited('api', 'waits'))).toBe('api limit 15:45 5m')
  expect(said(limited('api', 'waits'))).toMatch(/^Usage limit\. Continues by itself at 15:45\. *$/)
})

it('on another day: the day too in the session, and only "limit" where that does not fit', () => {
  const tomorrow = limited('api', 'waits', { continues: { state: 'waits', by: 'agent', at: iso(19, 9, 0), unseen: false, holds: false } })
  expect(said(tomorrow)).toContain('Continues by itself at tomorrow 09:00.')
  expect(inGroup(tomorrow)).toEqual(['api limit 5m'])
  expect(said(limited('api', 'waits', { continues: { ...tomorrow.continues!, at: iso(22, 9, 0) } }))).toContain('at Thu 09:00.')
})

it('over: needs you, marked and first, also where its computer is offline', () => {
  const plain = session('plain', { updated_at: iso(18, 14, 18) })
  for (const [over, then] of [
    [limited('api', 'over'), 'It has not continued. Send a message to go on.'],
    [limited('api', 'over', { ...gone, continues: unseen }), 'Its computer is offline, so it may have continued or not.'],
  ] as const) {
    expect(inGroup(plain, over)[0]).toBe('! api needs you 5m')
    expect(atHome(plain, over)[0]).toBe('! api @box needs you 5m')
    expect(header(over)).toBe('api needs you 5m')
    expect(said(over)).toContain(`The limit is over. ${then}`)
    expect(said(over)).not.toContain('Limit hit')
  }
  expect(atHome(limited('helper', 'over', { ...gone, role: 'concierge' }))[0]).toBe('! helper needs you 5m')
})

it('a trigger’s approval that waits there is marked as ever', () => {
  expect(inGroup(limited('api', 'waits', asks))).toEqual(['! api limit 15:45 5m'])
  expect(atHome(limited('api', 'waits', asks))[0]).toBe('! api @box limit 15:45 5m')
  expect(said(limited('api', 'waits', asks))).toContain('Trigger approval: check-ci')
})

it('without it, or with a word not known here: as before', () => {
  const muxtower = { state: 'waits', by: 'muxtower', at, unseen: false, holds: false } as unknown as Session['continues']
  for (const s of [limited('api', null), limited('api', 'sleeps'), limited('api', 'waits', { needs_you: true, continues: muxtower })]) {
    expect(inGroup(s)).toEqual(['! api error 5m'])
    expect(header(s)).toBe('api error 5m')
    expect(said(s)).toContain('Usage limit reached: Limit hit')
  }
})

it('nothing of it is cut: every row and header fits its width', () => {
  for (const s of [limited('api', 'waits', asks), limited('api', 'over', { updated_at: iso(16, 9, 0) })]) {
    const rows = [...groupRows(appState([s]), 'box', now), ...homeRows(appState([s]), now)].map((r) => r.text)
    for (const text of rows) expect([text.includes('…'), width(text) <= ROW_WIDTH]).toEqual([false, true])
    const top = sessionView(appState([s]), 'api', now).header
    expect([top.includes('…'), width(top) <= TEXT_WIDTH]).toEqual([false, true])
  }
})
