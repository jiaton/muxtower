import type { Continues, HeldInput, Session } from '@/lib/api/types'
import { type Line, claudeInput, gray, para, rule } from './scenes/terminal'
import type { World } from './world'

type Row = Pick<Continues, 'state'> & Partial<Continues> & { /** minutes from now to `at` */ in: number; offline?: true }

/** How far a usage limit is, one of each the hub can say: `?limits=<session id>:<name>,…`. */
const ROWS = {
  offered: { state: 'offered', in: 85, taps: ['at'] },
  reset: { state: 'offered', in: -4, taps: ['now'] },
  set: { state: 'waits', in: 85, taps: ['now', 'cancel'] },
  typing: { state: 'typing', in: -3 },
  draft: { state: 'blocked', in: -4, why: 'draft', taps: ['cancel'] },
  menu: { state: 'blocked', in: -4, why: 'menu', taps: ['cancel'] },
  unseen: { state: 'blocked', in: -4, why: 'unseen', taps: ['cancel'] },
  held: { state: 'blocked', in: -4, why: 'held', taps: ['cancel'] },
  not_known: { state: 'not_known', in: -5 },
  over: { state: 'over', in: -14, taps: ['now'] },
  away: { state: 'over', in: -14, unseen: true, taps: ['cancel'], offline: true },
  late: { state: 'over', in: -13 * 60, why: 'late', taps: ['now'] },
  late_away: { state: 'over', in: -13 * 60, why: 'late', unseen: true, offline: true },
  agent: { state: 'waits', in: 85, by: 'agent' },
  agent_over: { state: 'over', in: -14, by: 'agent', taps: ['now'] },
} satisfies Record<string, Row>

export type LimitRow = keyof typeof ROWS

/** What waits there for its owner to send or drop it: its dialog is gone. */
const HELD: HeldInput = {
  id: 'limit-held',
  kind: 'dialog',
  delivery: 'owner',
  late: false,
  box_unseen: false,
  text: 'Use the refund date, not the order date',
}

/** What the hub lists of a session in that row: its failed turn stands as it was, and `continues` says how it goes on. */
export function limitFields(row: LimitRow, now = Date.now()): Partial<Session> {
  const { in: minutes, offline, ...said }: Row = ROWS[row]
  const at = new Date(now + minutes * 60_000).toISOString()
  const since = new Date(Math.min(now, now + minutes * 60_000) - 50 * 60_000).toISOString()
  return {
    state: 'error', needs_attention: !offline, unread: false, updated_at: since,
    ...(row === 'held' ? { held_inputs: [HELD] } : {}),
    continues: { by: 'muxtower', at, unseen: false, holds: false, why: null, taps: [], ...said, failed_since: said.taps?.length ? since : null },
    pending: {
      state: 'error', tool_name: null, detail: 'You’ve hit your session limit', recommended: null, questions: [], options: [], resets_at: at,
      error: { kind: 'usage_limit', since },
    },
  } // prettier-ignore
}

const UNSENT = 'Then look at the failed refunds too'
/** What its terminal shows under what was said: its input box, empty but for what stands in the way. Null: as it is. */
export function limitFooter(row: LimitRow | undefined): Line[] | null {
  if (!row || row === 'menu') return null // the dialog the demo's story has there
  if (row === 'unseen') return []
  return row === 'draft' ? [rule(gray), para(UNSENT, '❯ ', '  '), rule(gray), gray('  ? for shortcuts')] : claudeInput
}

/** The rows `?limits=` asks for, by session. */
export function limitsKnob(query: URLSearchParams): ReadonlyMap<string, LimitRow> {
  const asked = (query.get('limits') ?? '').split(',').map((one) => one.split(':'))
  return new Map(asked.filter((one): one is [string, LimitRow] => one[1]! in ROWS))
}
/** Its computer is offline in that row. */
export const isAway = (row: LimitRow) => 'offline' in ROWS[row]

/** A tap on a session at its limit, as the hub takes it: null where it is not offered now, or is for another failure. Resumed
 *  now, its line goes in and the agent works on. */
export function tapLimit(
  world: World,
  id: string,
  tap: 'at' | 'now' | 'cancel',
  failedSince: unknown,
): { continues: Continues | null } | null {
  const was = world.session(id)?.continues
  if (!was?.taps?.includes(tap) || was.failed_since !== failedSince) return null
  const due = Date.parse(was.at) <= Date.now()
  const to = (said: Partial<Continues>): Continues => ({ ...was, by: 'muxtower', unseen: false, why: null, ...said })
  if (tap !== 'now') {
    const continues = tap === 'at' ? to({ state: 'waits', taps: ['now', 'cancel'] }) : to({ state: 'offered', taps: [due ? 'now' : 'at'] })
    world.mark(id, { continues: world.session(id)?.offline ? null : continues })
  } else {
    world.mark(id, { continues: to({ state: 'typing', taps: [], failed_since: null }) })
    world.play(id, [
      { after: 1500, session: { state: 'busy', pending: null, continues: null } },
      { after: 4000, session: { state: 'idle' } },
    ])
  }
  return { continues: world.session(id)?.continues ?? null }
}
