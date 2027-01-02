import { expect, it } from 'vitest'
import type { Continues, Session } from '@/lib/api/types'
import {
  asksForKeys,
  asksForTerminal,
  cardOf,
  continuesOf,
  markState,
  promptOf,
  quietLine,
  rowLine,
  shownState,
  tapLabel,
  tapsOf,
} from './continues'

// Each row of what the hub says of a resume after a usage limit, and what the app makes of it.
const now = new Date(2027, 0, 6, 14, 20).getTime()
const lifts = (day: number, hour: number, minute: number) => new Date(2027, 0, day, hour, minute).toISOString()
const since = lifts(6, 14, 0)
const ours: Continues = {
  state: 'waits', by: 'muxtower', at: lifts(6, 15, 45), unseen: false, holds: false, why: null, taps: [], failed_since: since,
} // prettier-ignore
const failed = { state: 'error', error: { kind: 'usage_limit', since } }
const session = (continues: object | null, more: object = {}) =>
  ({ state: 'error', needs_attention: true, needs_you: true, pending: failed, continues, ...more }) as unknown as Session

type Row = [name: string, of: Partial<Continues>, title: string, then: string, line: string, short: string, header: string]
const LOUD: Row[] = [
  ['offered, before the reset', { state: 'offered', taps: ['at'] }, 'Usage limit', 'Resets at 15:45.', 'Usage limit. Resets 15:45', 'Usage limit. Resets 15:45', 'Usage limit'],
  ['offered, after it', { state: 'offered', taps: ['now'] }, 'The limit is over', 'It has not continued.', 'Limit over, not continued', 'Limit over, not continued', 'Needs you'],
  ['blocked by a draft', { state: 'blocked', why: 'draft', taps: ['cancel'] }, 'The limit is over', 'There is unsent text in the terminal: send or clear it, then it continues.', 'Limit over, unsent text in the terminal', 'Limit over, unsent text', 'Needs you'],
  ['blocked by a menu', { state: 'blocked', why: 'menu', taps: ['cancel'] }, 'The limit is over', 'A menu is open in the terminal. Answer what it asks there, then it continues.', 'Limit over, a menu is open in the terminal', 'Limit over, a menu is open', 'Needs you'],
  ['blocked, the box not seen', { state: 'blocked', why: 'unseen', taps: ['cancel'] }, 'The limit is over', 'The terminal’s input box is not showing. Open the terminal to see why; it continues once the box is back.', 'Limit over, its input box is not showing', 'Limit over, no input box', 'Needs you'],
  ['blocked by a message held for it', { state: 'blocked', why: 'held', taps: ['cancel'] }, 'The limit is over', 'A message of yours waits to be sent. Send it, or drop it and the session continues by itself.', 'Limit over, a message of yours waits to be sent', 'Limit over, message waits', 'Needs you'],
  ['not known', { state: 'not_known' }, 'The limit is over', 'It may have continued. Open the terminal to see.', 'Limit over, may have continued', 'It may have continued', 'Needs you'],
  ['over', { state: 'over', taps: ['now'] }, 'The limit is over', 'It has not continued. Send a message to go on.', 'Limit over, not continued', 'Limit over, not continued', 'Needs you'],
  ['over, its computer offline, still set', { state: 'over', unseen: true, taps: ['cancel'] }, 'The limit is over', 'Its computer is offline, so it may have continued or not.', 'Limit over, its computer is offline', 'Limit over, computer offline', 'Needs you'],
  ['late', { state: 'over', why: 'late', taps: ['now'] }, 'The limit is over', 'The limit was over long ago, so it did not continue by itself.', 'Limit over, not continued', 'Limit over, not continued', 'Needs you'],
  ['late, its computer offline', { state: 'over', why: 'late', unseen: true }, 'The limit is over', 'The limit was over long ago, so it did not continue by itself.', 'Limit over, not continued', 'Limit over, not continued', 'Needs you'],
  ['blocked, something still runs in it', { state: 'blocked', why: 'running', taps: ['now', 'cancel'] }, 'The limit is over', 'Something still runs in this session. Look, then resume.', 'Limit over, something still runs in it', 'Limit over, still running', 'Needs you'],
  ['offered after the reset, something still runs in it', { state: 'offered', why: 'running', taps: ['now'] }, 'The limit is over', 'Something still runs in this session. Look, then resume.', 'Limit over, something still runs in it', 'Limit over, still running', 'Needs you'],
  ['over, something still runs in it', { state: 'over', why: 'running', taps: ['now'] }, 'The limit is over', 'Something still runs in this session. Look, then resume.', 'Limit over, something still runs in it', 'Limit over, still running', 'Needs you'],
  ['its line typed and not sent', { state: 'over', why: 'unsent' }, 'The limit is over', 'muxtower’s line was typed in the terminal but not sent. Send or clear what is in the input box.', 'Limit over, muxtower’s line was not sent', 'Limit over, line not sent', 'Needs you'],
  ['over, by its agent', { state: 'over', by: 'agent', taps: ['now'] }, 'The limit is over', 'It has not continued. Send a message to go on.', 'Limit over, not continued', 'Limit over, not continued', 'Needs you'],
] // prettier-ignore

it.each(LOUD)('needs the owner: %s', (_, of, title, then, line, short, header) => {
  const c = { ...ours, ...of }
  expect(cardOf(c, now, true)).toEqual({ title, then })
  expect(rowLine(c, now)).toEqual({ whole: line, short })
  expect(quietLine(c, now)).toBeNull()
  expect(shownState(session(c))).toEqual({ label: header, tone: 'needs_permission' })
  expect(markState(session(c))).toBe('attention')
  expect(promptOf(session(c))).toBe(failed)
  expect(tapsOf(c)).toEqual(of.taps ?? [])
})

it.each([
  ['set', { state: 'waits', taps: ['cancel'] }, 'Usage limit. Continues at 15:45.', 'Continues 15:45', 'Limit · 15:45'],
  ['its line on the way', { state: 'typing' }, 'Continuing…', 'Continuing…', 'Continuing…'],
  [
    'by its agent',
    { state: 'waits', by: 'agent' },
    'Usage limit. Continues by itself at 15:45.',
    'Usage limit. Continues 15:45',
    'Limit · 15:45',
  ],
] as [string, Partial<Continues>, string, string, string][])('nobody is needed: %s', (_, of, said, whole, short) => {
  const c = { ...ours, ...of }
  expect(cardOf(c, now, true)).toBeNull()
  expect(quietLine(c, now)).toBe(said)
  expect(rowLine(c, now)).toEqual({ whole, short })
  expect(shownState(session(c, { needs_you: false }))).toEqual({ label: 'Usage limit', tone: 'idle' })
  expect(markState(session(c))).toBe('idle')
  expect(promptOf(session(c))).toBeNull()
  expect(tapsOf(c)).toEqual(of.taps ?? [])
})

it('once its time has passed muxtower’s line comes soon, and that time is not said any more; its agent’s own as before', () => {
  const at = Date.parse(ours.at)
  for (const [when, said, whole, short] of [
    [at - 1, 'Usage limit. Continues at 15:45.', 'Continues 15:45', 'Limit · 15:45'],
    [at, 'Usage limit. Continues soon.', 'Continues soon', 'Limit · soon'],
  ] as const) {
    expect(quietLine(ours, when)).toBe(said)
    expect(rowLine(ours, when)).toEqual({ whole, short })
  }
  const own = { ...ours, by: 'agent' } as const
  expect(quietLine(own, at)).toBe('Usage limit. Continues by itself at 15:45.')
  expect(rowLine(own, at).short).toBe('Limit · 15:45')
})

it('a state, or who makes it go on, that is not known here, or not of the two together: as none', () => {
  const unknown = [
    { state: 'asks' },
    { by: 'cloud' },
    { by: 'agent', state: 'offered' },
    { by: 'agent', state: 'typing' },
    { by: 'agent', state: 'blocked' },
    { by: 'agent', state: 'not_known' },
  ]
  for (const of of unknown) {
    const s = session({ ...ours, ...of })
    expect(continuesOf(s)).toBeNull()
    expect(markState(s)).toBe('error')
    expect(shownState(s)).toEqual({ label: 'Error', tone: 'error' })
    expect(promptOf(s)).toBe(failed)
  }
})

it('a reason not known here: its state’s card without it', () => {
  const newer = { ...ours, why: 'moon' } as unknown as Continues
  expect(cardOf({ ...newer, state: 'over' }, now, true)).toEqual(cardOf({ ...ours, state: 'over' }, now, true))
  for (const c of [newer, ours]) {
    const blocked = { ...c, state: 'blocked' } as const
    const then = 'It has not continued yet. Open the terminal to see why.'
    expect(cardOf(blocked, now, true)).toEqual({ title: 'The limit is over', then })
    expect(rowLine(blocked, now)).toEqual({ whole: 'Limit over, not continued', short: 'Limit over, not continued' })
    expect(asksForTerminal(blocked)).toBe(true)
  }
})

it('over, for a reason not known here: in the list too it has just not continued, and asks for no keys', () => {
  const over = { ...ours, state: 'over', why: 'moon' } as unknown as Continues
  expect(rowLine(over, now)).toEqual({ whole: 'Limit over, not continued', short: 'Limit over, not continued' })
  expect([asksForKeys(over), asksForTerminal(over)]).toEqual([false, false])
})

it('its line typed and not sent: keys in its terminal end that, and its words stand where no terminal can be opened', () => {
  const unsent = { ...ours, state: 'over', why: 'unsent' } as const
  expect([asksForKeys(unsent), asksForTerminal(unsent)]).toEqual([true, true])
  expect(cardOf(unsent, now, false)).toEqual(cardOf(unsent, now, true))
  const empty = { ...unsent, why: null, taps: ['now' as const] } // the box is empty again
  expect([asksForKeys(empty), asksForTerminal(empty)]).toEqual([false, false])
})

it('set and due, something still runs in it: said beside its Resume now, and the list says only that it comes', () => {
  const at = Date.parse(ours.at)
  const due = { ...ours, why: 'running', taps: ['now', 'cancel'] } as Continues
  expect(quietLine(due, at)).toBe('Usage limit. Continues soon. Something still runs in this session. Look, then resume.')
  expect(quietLine({ ...due, taps: ['cancel'] }, at)).toBe('Usage limit. Continues soon.') // no tap to say it for
  for (const behind of [10_000, 180_000]) {
    // this clock is behind the hub's, which offers Resume now already
    expect(quietLine(due, at - behind)).toBe('Usage limit. Continues soon. Something still runs in this session. Look, then resume.')
    expect(quietLine({ ...due, why: null }, at - behind)).toBe('Usage limit. Continues soon.')
    expect(rowLine(due, at - behind)).toEqual({ whole: 'Continues soon', short: 'Limit · soon' })
  }
  expect(rowLine(due, at)).toEqual({ whole: 'Continues soon', short: 'Limit · soon' })
})

// The rule itself: the hub takes the tap on Resume now as the owner's yes to what still runs there.
const STATES: Record<Continues['state'], true> = {
  offered: true, waits: true, typing: true, blocked: true, not_known: true, over: true,
} // prettier-ignore
it.each(Object.keys(STATES) as Continues['state'][])('never Resume now beside words that leave out what still runs: %s', (state) => {
  const at = Date.parse(ours.at)
  for (const when of [at - 180_000, at - 10_000, at, at + 60_000])
    for (const by of ['muxtower', 'agent'] as const)
      for (const unseen of [false, true])
        for (const taps of [['now'], ['now', 'cancel'], ['at', 'now']] as Continues['taps'][])
          for (const opens of [true, false]) {
            const c: Continues = { ...ours, state, by, unseen, taps, why: 'running' }
            expect(quietLine(c, when) ?? cardOf(c, when, opens)?.then).toContain('Something still runs in this session. Look, then resume.')
          }
})

it('something still runs in it: to its terminal, and no keys; not said where nothing would resume it', () => {
  for (const [state, taps] of [
    ['blocked', ['now', 'cancel']],
    ['offered', ['now']],
    ['over', ['now']],
  ] as const) {
    const c = { ...ours, state, why: 'running', taps: [...taps] } as Continues
    expect([asksForKeys(c), asksForTerminal(c)]).toEqual([false, true])
  }
  const gone = { ...ours, state: 'over', why: 'running', unseen: true } as Continues
  expect(cardOf(gone, now, true)?.then).toBe('Its computer is offline, so it may have continued or not.')
  expect(asksForTerminal(gone)).toBe(false)
})

it('offers what the hub names and nothing else: no word not known here, and nothing without the failure it is for', () => {
  const taps = ['cancel', 'later', 'now'] as unknown as Continues['taps']
  expect(tapsOf({ ...ours, taps })).toEqual(['now', 'cancel']) // in the order they are drawn
  expect(tapsOf({ ...ours, taps, failed_since: null })).toEqual([])
  expect(tapsOf({ ...ours, taps: undefined })).toEqual([])
})

it.each([
  ['not_known', null, 'It may have continued.'],
  ['blocked', null, 'It has not continued yet.'],
  ['blocked', 'unseen', 'The terminal’s input box is not showing. It continues once the box is back.'],
] as const)('a card that cannot open a terminal sends nobody there: %s, %s', (state, why, then) => {
  expect(cardOf({ ...ours, state, why }, now, false)).toEqual({ title: 'The limit is over', then })
})

it('a day that is not today is said, without "at"', () => {
  const at = lifts(7, 9, 0)
  expect(cardOf({ ...ours, at, state: 'offered', taps: ['at'] }, now, true)?.then).toBe('Resets tomorrow 09:00.')
  expect(tapLabel('at', { ...ours, at }, now)).toBe('Resume tomorrow 09:00')
  expect(tapLabel('at', { ...ours, at: lifts(8, 9, 0) }, now)).toBe('Resume Fri 09:00')
  expect(tapLabel('at', ours, now)).toBe('Resume at 15:45')
  expect(quietLine({ ...ours, at }, now)).toBe('Usage limit. Continues tomorrow 09:00.')
  expect(quietLine({ ...ours, at, by: 'agent' }, now)).toBe('Usage limit. Continues by itself tomorrow 09:00.')
  expect(rowLine({ ...ours, at }, now)).toEqual({ whole: 'Continues tomorrow 09:00', short: 'Limit · tomorrow 09:00' })
})

it('what needs the owner has its card where the hub says no `needs_attention`, its computer being offline; the offer goes by it', () => {
  const offline = { needs_attention: false, pending: null }
  for (const state of ['over', 'blocked', 'not_known'] as const)
    expect(promptOf(session({ ...ours, state }, offline))).toMatchObject({ state: 'error', options: [] })
  for (const state of ['offered', 'waits', 'typing'] as const) expect(promptOf(session({ ...ours, state }, offline))).toBeNull()
})
