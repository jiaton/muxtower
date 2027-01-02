import { expect, it } from 'vitest'
import { continuesOf, tapsOf } from '@/lib/continues'
import { type LimitRow, limitFields, limitsKnob } from './limits-knob'
import { demoSession } from './scenes/session'
import { respond } from './server'
import { DEMO_DAEMON } from './scenes/session'
import { World } from './world'

/** One session in that row, and the demo's hub. */
function at(row: LimitRow) {
  const runs: (() => void)[] = []
  const scene = { session: demoSession({ id: 'a', name: 'writer', cwd: '/w', ...limitFields(row) }), history: [], footer: [], items: [] }
  const world = new World([scene], (run) => void runs.push(run))
  const call = (method: string, query = '', body?: object) =>
    respond(
      world,
      new Request(`${DEMO_DAEMON.url}/v1/sessions/a/resume-after-limit${query}`, {
        method,
        ...(body ? { body: JSON.stringify(body) } : {}),
      }),
    )
  return { world, call, now: () => world.session('a')!, run: () => runs.splice(0).forEach((r) => r()) }
}

it('each row as the hub lists it: whom it needs, and a failure to send back only where something can be tapped', () => {
  const needs = (row: LimitRow) => [at(row).now().needs_attention, at(row).now().needs_you]
  for (const row of [
    'offered',
    'reset',
    'draft',
    'menu',
    'unseen',
    'held',
    'not_known',
    'over',
    'running',
    'unsent',
    'late',
    'agent_over',
  ] as const)
    expect(needs(row)).toEqual([true, true])
  for (const row of ['set', 'due', 'running_due', 'typing', 'agent'] as const) expect(needs(row)).toEqual([true, false])
  for (const row of ['away', 'late_away'] as const) expect(needs(row)).toEqual([false, true])
  expect(tapsOf(continuesOf(at('set').now())!)).toEqual(['cancel']) // not before its reset
  expect(tapsOf(continuesOf(at('running').now())!)).toEqual(['now', 'cancel']) // the tap counts for what still runs
  expect(at('typing').now().continues?.failed_since).toBeNull()
  expect([...limitsKnob(new URLSearchParams('limits=a:set,b:nothing'))]).toEqual([['a', 'set']])
})

it('a tap as the hub takes it: set, taken back, gone on; not for another failure, nor one not offered', async () => {
  const { call, now } = at('offered')
  const failed_since = now().continues!.failed_since!
  const changed = await call('POST', '', { when: 'reset', failed_since: '2020-01-01T00:00:00Z' })
  expect([changed.status, ((await changed.json()) as { code: string }).code]).toEqual([409, 'limit_changed'])
  expect((await call('POST', '', { when: 'now', failed_since })).status).toBe(409)
  expect((await call('POST', '', { when: 'reset', failed_since })).status).toBe(200)
  expect(now()).toMatchObject({ needs_you: false, continues: { state: 'waits', taps: ['cancel'] } })
  expect((await call('DELETE', `?failed_since=${encodeURIComponent(failed_since)}`)).status).toBe(200)
  expect(now()).toMatchObject({ needs_you: true, continues: { state: 'offered', taps: ['at'] } })
})

it('resumed now it waits a moment, its line goes in and the agent works on', async () => {
  const { call, now, run } = at('reset')
  const failed_since = now().continues!.failed_since!
  expect(await (await call('POST', '', { when: 'now', failed_since })).json()).toMatchObject({
    state: 'waits',
    taps: ['cancel'],
    failed_since,
  })
  expect(now().needs_you).toBe(false)
  run()
  expect(now()).toMatchObject({ state: 'idle', continues: null, pending: null })
})

it('taken back before its line goes in, nothing goes in', async () => {
  const { call, now, run } = at('due')
  const failed_since = now().continues!.failed_since!
  await call('POST', '', { when: 'now', failed_since })
  await call('DELETE', `?failed_since=${encodeURIComponent(failed_since)}`)
  run()
  expect(now()).toMatchObject({ state: 'error', continues: { state: 'offered', taps: ['now'] } })
})

it('what is so already is no error: set twice, sent off twice, and nothing to take back; but it is once its line is on the way', async () => {
  const since = (x: ReturnType<typeof at>) => x.now().pending!.error!.since!
  const cancel = (x: ReturnType<typeof at>) => x.call('DELETE', `?failed_since=${encodeURIComponent(since(x))}`)
  for (const row of ['offered', 'reset', 'agent'] as const) {
    const x = at(row)
    const was = x.now().continues
    const said = await cancel(x)
    expect([said.status, await said.json()]).toEqual([200, was])
  }
  for (const row of ['typing', 'not_known', 'over'] as const) expect((await cancel(at(row))).status).toBe(409)
  const set = at('set')
  expect((await set.call('POST', '', { when: 'reset', failed_since: since(set) })).status).toBe(200)
  expect(set.now().continues).toMatchObject({ state: 'waits', taps: ['cancel'] })
  expect((await set.call('POST', '', { when: 'now', failed_since: since(set) })).status).toBe(409) // not before its reset
  const sent = at('reset')
  for (let n = 0; n < 2; n++) expect((await sent.call('POST', '', { when: 'now', failed_since: since(sent) })).status).toBe(200)
})
