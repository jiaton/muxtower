import { describe, expect, it } from 'vitest'
import { TEXT_WIDTH } from '@/display/limits'
import { width } from '@/display/text'
import type { Session } from '@/hub/types'
import { follow, initialNav, type AppState } from '@/state/model'
import { NOW, appState, session, waiting } from '@/test/fixtures'
import { leftOut } from './request'
import { replyAct } from './reply'
import { sessionAct, sessionView } from './session'

// A request is read to its end before it can be approved; one that is not all there can only be declined here.

type Pending = NonNullable<Session['pending']>
const asks = (detail: string | null, over: Partial<Pending> = {}): Session => {
  const s = waiting('a', '2026-10-18T11:00:00Z', { last_message: 'What led to it.' })
  return { ...s, pending: { ...s.pending!, tool_name: null, detail, request_id: 'c-1', ...over } }
}
const lines = (n: number) => Array.from({ length: n }, (_, i) => `make step-${i + 1}`).join('\n')
const question = (text: string, more: object[] = []): Session =>
  session('a', {
    state: 'needs_answer',
    needs_attention: true,
    pending: {
      state: 'needs_answer',
      request_id: 'q-1',
      options: [],
      questions: [{ question: text, options: [{ label: 'SQLite' }, { label: 'Postgres' }] }, ...more],
    } as unknown as Pending,
  })

const opened = (s: Session, cursor?: string): AppState =>
  appState([s], {
    nav: { ...initialNav(), stack: [{ screen: 'session', id: 'a' }], cursors: cursor ? { 'session:a': cursor } : {} },
  })
type Step = 'down' | 'up' | 'select'
/** What the steps lead to: the state, and every command they sent. */
function go(state: AppState, ...steps: Step[]) {
  const commands = []
  for (const step of steps) {
    const out = sessionAct(state, 'a', step, NOW)
    if (out.command) commands.push(out.command)
    expect(out.listen).toBeUndefined() // none of it starts to record
    state = { ...state, nav: out.nav, notice: out.notice === undefined ? state.notice : out.notice }
  }
  return { state, commands }
}
const look = (state: AppState) => sessionView(state, 'a', NOW)
const at = (state: AppState) => look(state).body.find((l) => l.startsWith('>')) ?? null
/** A new list from the hub, as the controller takes it in. */
const told = (state: AppState, s: Session): AppState => ({ ...state, ...follow(state, [s]) })
const quiet = (state: AppState): AppState => ({ ...state, notice: null })

describe('read to its end', () => {
  it('four lines: as ever, the cursor on the first option', () => {
    const state = opened(asks(lines(4)))
    expect(at(state)).toContain('Yes')
    expect(go(state, 'select', 'select').commands).toMatchObject([{ type: 'approve', option: 'allow', expected: 'c-1' }])
  })

  it('five lines: whole on its page, no cursor though options are in view; a swipe goes to the first one', () => {
    const state = opened(asks(lines(5)))
    expect(look(state).body.slice(0, 5)).toEqual(lines(5).split('\n'))
    expect(look(state).body.join()).toContain('Yes')
    expect(at(state)).toBeNull()
    const tapped = go(state, 'select')
    expect(look(tapped.state).footer).toBe('Swipe down to choose')
    expect(at(tapped.state)).toBeNull()
    const chosen = go(tapped.state, 'down')
    expect(at(chosen.state)).toContain('Yes')
    expect(go(chosen.state, 'select', 'select').commands).toMatchObject([{ type: 'approve', option: 'allow' }])
  })

  it('long: page by page, every line of it, and no swipe past the end chooses', () => {
    let state = opened(asks(lines(30)))
    expect(look(state).footer).toBe('1/5 · scroll to the end')
    const seen = new Set<string>()
    for (let page = 1; page <= 5; page++) {
      for (const line of look(state).body) seen.add(line)
      expect(at(state)).toBeNull()
      if (page < 5) state = go(state, 'down').state
    }
    expect([...seen]).toEqual(expect.arrayContaining(lines(30).split('\n')))
    expect(look(state).footer).toBe('5/5 · swipe down to choose')
    const on = go(state, 'down')
    expect(at(on.state)).toContain('Yes')
    expect(look(on.state).footer).not.toMatch(/tap again/)
    const past = go(on.state, 'down', 'down', 'down', 'down', 'down')
    expect(past.commands).toEqual([])
    expect(past.state.nav.armed).toBeNull()
  })

  it('a tap before the end says so, chooses nothing and records nothing', () => {
    const { state, commands } = go(opened(asks(lines(30))), 'down', 'select', 'select')
    expect(look(state).footer).toBe('Scroll to the end first')
    expect([commands, state.nav.armed]).toEqual([[], null])
  })

  it('up from the first option is its last page again, and it stays read', () => {
    const end = go(opened(asks(lines(30))), 'down', 'down', 'down', 'down', 'down', 'up').state
    expect(at(end)).toBeNull()
    expect(look(end).body).toContain('make step-30')
    const top = go(end, 'up', 'up', 'up', 'up', 'up').state
    expect(look(top).body[0]).toBe('make step-1')
    for (const state of [top, go(top, 'down').state]) expect(look(go(state, 'select').state).footer).toBe('Swipe down to choose')
  })

  it('what stands under the options is read after the last one, and back', () => {
    const on = go(opened(asks(lines(30))), 'down', 'down', 'down', 'down', 'down', 'down').state
    expect(at(on)).toContain('No')
    const below = go(on, 'down').state
    expect(at(below)).toBeNull()
    expect(look(below).body).toContain('What led to it.')
    expect(at(go(below, 'up', 'up').state)).toContain('No')
  })

  it('a cursor kept from before counts for nothing until then', () => {
    const state = opened(asks(lines(30)), 'allow')
    expect(at(state)).toBeNull()
    expect(go(state, 'select', 'select').commands).toEqual([])
    expect(at(opened(asks(lines(30)), 'read'))).toBeNull()
    expect(look(opened(asks(lines(30)), 'read')).body[0]).toBe('make step-1')
  })
})

describe('a request that changes', () => {
  const read = (s: Session) => go(opened(s), 'down', 'down', 'down', 'down', 'down').state
  const again: [string, Session][] = [
    ['another', asks(lines(31), { request_id: 'c-2' })],
    ['other words under its id', asks(`${lines(29)}\nrm -rf made-up`)],
    ['more of it left out', asks(lines(30), { detail_left_out: 9 })],
  ]
  it.each(again)('%s: read anew from its top, nothing armed, and said', (_, next) => {
    for (const state of [read(asks(lines(30))), go(read(asks(lines(30))), 'select').state]) {
      const changed = told(quiet(state), next)
      expect(look(changed).body[0]).toBe('make step-1')
      expect(look(changed).footer).toBe('The request changed')
      expect([at(changed), changed.nav.armed]).toEqual([null, null])
      if (!next.pending!.detail_left_out) expect(go(changed, 'select', 'select').commands).toEqual([])
    }
  })

  it('also where the list was read without what was read of it being looked at again', () => {
    const changed = { ...read(asks(lines(30))), sessions: [asks(lines(31), { request_id: 'c-2' })] }
    expect(at(changed)).toBeNull()
    expect(go(changed, 'select', 'select').commands).toEqual([])
  })

  it('half read, it starts from the top too', () => {
    const half = quiet(go(opened(asks(lines(30))), 'down', 'down').state)
    expect(look(told(half, again[0][1])).body[0]).toBe('make step-1')
  })

  it('told again with the same words, it stays read; gone in between, it does not', () => {
    const s = asks(lines(30))
    expect(at(told(read(s), { ...s, updated_at: '2026-10-18T11:59:00Z' } as Session))).toContain('Yes')
    const back = told(told(read(s), session('a')), s)
    expect(at(back)).toBeNull()
    expect(look(back).body[0]).toBe('make step-1')
    const half = told(told(go(opened(s), 'down', 'down', 'down', 'down').state, session('a')), s)
    expect(look(half).footer).toBe('1/5 · scroll to the end')
  })

  it('options that come later leave it read, and let go what was armed', () => {
    const s = asks(lines(30))
    const armed = go(read(s), 'select').state
    const more = told(armed, asks(lines(30), { options: [{ key: 'allow', label: 'Always' }, { key: 'deny', label: 'No' }] as Pending['options'] })) // prettier-ignore
    expect(more.nav.armed).toBeNull()
    expect(at(more)).toContain('Always')
  })

  it('what the last answer said stays in the footer when the next one comes at once', () => {
    const sent = { ...read(asks(lines(30))), notice: 'Sent' }
    expect(look(told(sent, asks('make b', { request_id: 'c-2' }))).footer).toBe('Sent')
  })
})

describe('one that is not all there', () => {
  // The app's rule (`request-cut.ts`), with the cases of its test.
  it.each<[string, Partial<Pending>, 'cut' | 'unknown' | null]>([
    ['whole', {}, null],
    ['4000 characters', { detail: 'x'.repeat(4000) }, null],
    ['the daemon counts', { detail: `${'x'.repeat(4000)}…`, detail_left_out: 1 }, 'cut'],
    ['an older daemon', { detail: `${'x'.repeat(4000)}…` }, 'cut'],
    ['the count alone', { detail_left_out: 12 }, 'cut'],
    ['cut off the screen', { detail: 'npm test -- --grep "pay…' }, 'cut'],
    ['blank lines after the cut', { detail: 'npm test…\n\n' }, 'cut'],
    ['no words', { detail: null }, 'unknown'],
    ['blank words', { detail: ' \n ' }, 'unknown'],
    ['the notice only', { detail: 'Claude needs your permission', detail_is_notice: true }, 'unknown'],
  ])('%s', (_, over, kind) => {
    const s = asks('npm test', over)
    expect(leftOut(s.pending!)).toBe(kind)
    const offered = look(go(opened(s), ...Array<Step>(99).fill('down')).state)
    expect(offered).toBeTruthy()
  })

  it('short: what there is, that it is cut, and Deny alone, in two taps', () => {
    const state = opened(asks('npm test…'))
    expect(look(state).body.slice(0, 3)).toEqual(['npm test…', 'Cut: review in the app', expect.stringMatching(/^>\s+Deny$/)])
    expect(go(state, 'select', 'select').commands).toEqual([{ type: 'deny', id: 'a', expected: 'c-1' }])
    expect(go(state, 'select').commands).toEqual([])
  })

  it('long: read as any other, and denied from any page', () => {
    const state = opened(asks(`${lines(30)}…`))
    expect(look(state).footer).toBe('1/5 · tap: deny · 2× back')
    const first = go(state, 'select').state
    expect(look(first).body[0]).toBe('make step-1')
    expect(look(first).footer).toBe('tap again: Deny')
    expect(go(first, 'select').commands).toEqual([{ type: 'deny', id: 'a', expected: 'c-1' }])
    expect(go(first, 'down').state.nav.armed).toBeNull()
    const end = go(state, 'down', 'down', 'down', 'down').state
    expect(look(end).body).toContain('Cut: review in the app')
    expect(at(go(end, 'down').state)).toMatch(/Deny$/)
  })

  it('nothing known: said so, and without a key that says no there is no choice at all', () => {
    expect(look(opened(asks(null, { tool_name: 'Bash' }))).body.slice(0, 3)).toEqual([
      'BASH',
      'Not known here: review in the app',
      expect.stringMatching(/Deny$/),
    ])
    const s = asks('npm test…', { can_deny: false })
    expect(look(opened(s)).body.join('\n')).not.toMatch(/Deny|Yes/)
    expect(sessionAct(opened(s), 'a', 'select', NOW)).toMatchObject({ listen: 'start' }) // reading: as where nothing is asked
  })
})

describe('long options', () => {
  /** Their letters alone: a word too long for a line is broken where it ends. */
  const bare = (own: string[]) =>
    own
      .map((l) => l.replace(/^>/, ''))
      .join('')
      .replace(/\s/g, '')
  const LONG = "Yes, and don't ask again for made-up-build commands in /srv/made-up/clients/a-long-customer-name/services/shop-api"
  const offers = (label: string) =>
    asks('make build', { options: [{ key: 'allow', label }, { key: 'deny', label: 'No' }] as Pending['options'] }) // prettier-ignore

  it('stand there whole, the mark before the first line and the others under it', () => {
    const body = look(opened(offers(LONG))).body
    const own = body.slice(
      1,
      body.findIndex((l) => l.trim() === 'No'),
    )
    expect(own.length).toBeGreaterThan(1)
    expect(own[0]).toMatch(/^>/)
    expect(own[1]).toMatch(/^\s/)
    expect(bare(own)).toBe(`${LONG}(suggested)`.replace(/\s/g, ''))
    for (const line of own) expect(width(line)).toBeLessThanOrEqual(TEXT_WIDTH)
  })

  it('the page shows all lines of the one the cursor is on', () => {
    const many = Array.from({ length: 5 }, (_, i) => ({ key: `${i}`, label: `${i} ${LONG}` }))
    let state = opened(asks('make build', { options: many as Pending['options'], recommended: null }))
    for (const { label } of many) {
      expect(bare(look(state).body)).toContain(label.replace(/\s/g, ''))
      expect(at(state)).toContain(label.slice(0, 9))
      state = go(state, 'down').state
    }
  })

  it('one that no page can hold: only Deny', () => {
    const body = look(opened(offers('word '.repeat(400)))).body
    expect(body.slice(0, 3)).toEqual(['make build', 'Cut: review in the app', expect.stringMatching(/Deny$/)])
  })
})

describe('questions', () => {
  it('one of five lines or more is read to its end, each of them for itself', () => {
    const second = { question: lines(12), options: [{ label: 'Redis' }, { label: 'None' }] }
    const state = opened(question(lines(12), [second]))
    expect(at(state)).toBeNull()
    expect(go(state, 'select', 'select').commands).toEqual([])
    const next = go(state, 'down', 'down', 'select', 'select')
    expect(next.commands).toEqual([])
    expect(look(next.state).body[0]).toMatch(/^2\/2/)
    expect(at(next.state)).toBeNull()
    expect(look(go(next.state, 'down').state).body).toContain('make step-12')
    const sent = go(next.state, 'down', 'down', 'select', 'select').commands
    expect(sent).toMatchObject([{ type: 'answer', answers: [['SQLite'], ['Redis']] }])
  })

  it('a tick leaves it read', () => {
    const multi = { question: lines(6), multi_select: true, options: [{ label: 'Auth' }, { label: 'Search' }] }
    const s = question('x')
    const state = opened({ ...s, pending: { ...s.pending!, questions: [multi] } } as unknown as Session)
    expect(at(go(state, 'down', 'select').state)).toContain('[x] Auth')
  })
})

it('a letter the font lacks is seen to be there, once for a run of them', () => {
  const body = look(opened(asks('rm 𒀀𒀁 a\u0007b', { options: [{ key: 'allow', label: 'Yes 𒀀' }] as Pending['options'] }))).body
  expect(body[0]).toBe('rm [?] a[?]b')
  expect(body[1]).toContain('Yes [?]')
})

it('the lines of a page always fit what the glasses take', () => {
  // Narrow letters of three bytes each: a page of them is more than a container holds, and its end would not be drawn.
  const s = asks('\u2022'.repeat(3000))
  expect(look(opened(s)).footer).toMatch(/tap: deny/)
  expect(go(opened(s), 'select', 'select').commands).toMatchObject([{ type: 'deny' }])
  expect(look(opened(asks('\u6c49'.repeat(3000)))).footer).toMatch(/scroll to the end/) // Chinese fits
})

it('what is spoken goes as a message, never as an answer', () => {
  const voice = { session: 'a', mode: 'tap', phase: 'ready', text: 'yes' } as const
  expect(replyAct({ ...opened(asks(lines(30))), voice }, voice, 'select').command).toEqual({ type: 'input', id: 'a', text: 'yes' })
})
