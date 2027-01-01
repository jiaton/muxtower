import { delay, http, HttpResponse } from 'msw'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { END_ACCESS_MS, endAccess, readStanding } from './end-access'

const own = { 'x-muxtower-auth': 'invalid-credentials' }
const refused = () => HttpResponse.json({ detail: 'nope' }, { status: 401, headers: own })
const gate = () => HttpResponse.json({ detail: 'sign in' }, { status: 401 })
const device = (name: string, current = false) => ({ name, current, created_at: '2026-01-01T00:00:00Z', last_used_at: null })
const HUB = { url: null, name: null, connected: false }

let asked: string[]
type Answer = () => Response | Promise<Response>
/** The daemon, each answer as given; every request noted in its order. */
function daemon(answers: Partial<Record<'me' | 'devices' | 'hub' | 'nodes' | 'end', Answer>> = {}) {
  asked = []
  const on =
    (what: keyof typeof answers, usual: Answer): Answer =>
    () => (asked.push(what), (answers[what] ?? usual)())
  server.use(
    http.get(
      `${DAEMON_URL}/v1/me`,
      on('me', () => HttpResponse.json({ token_name: 'Made-up phone', daemon_name: 'box' })),
    ),
    http.get(
      `${DAEMON_URL}/v1/devices`,
      on('devices', () => HttpResponse.json([device('Made-up phone', true), device('laptop')])),
    ),
    http.get(
      `${DAEMON_URL}/v1/hub`,
      on('hub', () => HttpResponse.json(HUB)),
    ),
    http.get(
      `${DAEMON_URL}/v1/nodes`,
      on('nodes', () => HttpResponse.json([])),
    ),
    http.delete(`${DAEMON_URL}/v1/devices/:name`, ({ params, request }) => {
      expect([params.name, request.headers.get('authorization')]).toEqual(['Made-up phone', 'Bearer good'])
      return on('end', () => new HttpResponse(null, { status: 204 }))()
    }),
  )
  return addDaemon('good')
}
const entry = () => useDaemonsStore.getState().daemons[0]

beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] }))
afterEach(() => vi.useRealTimers())
const settled = async <T>(work: Promise<T>, ms = END_ACCESS_MS) => {
  let result: { value: T; after: number } | undefined
  const start = Date.now()
  void work.then((value) => (result = { value, after: Date.now() - start }))
  for (let at = 0; at <= ms && !result; at += 100) await vi.advanceTimersByTimeAsync(100)
  return result
}

describe('ending this device’s own access', () => {
  it('asks who it is, then ends that device; marked before, and nothing dropped by it', async () => {
    const d = daemon()
    const before = vi.fn(() => expect(asked).not.toContain('end'))
    expect((await settled(endAccess(d, { before })))?.value).toEqual({ state: 'ended' })
    expect(asked[0]).toBe('me')
    expect(asked.at(-1)).toBe('end')
    expect(before).toHaveBeenCalledTimes(1)
    expect(entry()).toMatchObject({ token: 'good' })
  })

  it.each([
    ['refused before', { me: refused }],
    ['refused as it ends', { end: refused }],
    ['gone meanwhile', { end: () => HttpResponse.json({ detail: "no device named 'Made-up phone'" }, { status: 404 }) }],
  ])('%s: it has ended', async (_, answers) => {
    expect((await settled(endAccess(daemon(answers))))?.value).toEqual({ state: 'ended' })
  })

  it.each([
    ['a sign-in page in front of it all', { me: gate }, undefined],
    ['a sign-in page before the end', { end: gate }, 'Made-up phone'],
    ['an error', { end: () => HttpResponse.json({ detail: 'x' }, { status: 502 }) }, 'Made-up phone'],
    ['no such address', { end: () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 }) }, 'Made-up phone'],
    ['nobody there', { me: () => HttpResponse.error() }, undefined],
  ])('%s: not known', async (_, answers, name) => {
    expect((await settled(endAccess(daemon(answers))))?.value).toEqual({ state: 'silent', name })
  })

  it('no answer to the end: it has ended where the daemon then refuses this device', async () => {
    let gone = false
    const d = daemon({
      me: () => (gone ? refused() : HttpResponse.json({ token_name: 'Made-up phone', daemon_name: 'box' })),
      end: async () => ((gone = true), await delay('infinite'), HttpResponse.json({})),
    })
    const result = await settled(endAccess(d))
    expect(result?.value).toEqual({ state: 'ended' })
    expect(result?.after).toBeLessThanOrEqual(END_ACCESS_MS)
  })

  it.each(['me', 'devices', 'hub', 'nodes', 'end'] as const)('never longer than its time, whichever is silent: %s', async (silent) => {
    const result = await settled(endAccess(daemon({ [silent]: async () => (await delay('infinite'), HttpResponse.json({})) })))
    expect(result?.after).toBeLessThanOrEqual(END_ACCESS_MS)
    expect(result?.value.state).toBe(silent === 'me' || silent === 'end' ? 'silent' : 'ended')
  })

  it('the shared token is never ended', async () => {
    const d = daemon({
      me: () => HttpResponse.json({ token_name: 'shared', daemon_name: 'box' }),
      devices: () => HttpResponse.json([device('laptop')]),
    })
    expect((await settled(endAccess(d)))?.value).toEqual({ state: 'shared' })
    expect(asked).not.toContain('end')
  })

  it('the last one: said first, ended once that was seen', async () => {
    const d = daemon({ devices: () => HttpResponse.json([device('Made-up phone', true)]) })
    const before = vi.fn()
    expect((await settled(endAccess(d, { before })))?.value).toEqual({ state: 'last', name: 'Made-up phone' })
    expect(asked).not.toContain('end')
    expect(before).not.toHaveBeenCalled()
    expect((await settled(endAccess(d, { lastSeen: true })))?.value).toEqual({ state: 'ended' })
  })
})

describe('what is known before', () => {
  const joined = () => HttpResponse.json({ ...HUB, url: 'https://hub.example' })
  const alone = () => HttpResponse.json([device('Made-up phone', true)])
  it.each([
    ['another device', {}, false],
    ['none other, in no hub', { devices: alone }, true],
    ['none other but a hub’s keys', { devices: () => HttpResponse.json([device('Made-up phone', true), device('direct:x')]) }, true],
    ['none other, joined, and none joined to it', { devices: alone, hub: joined }, false],
    [
      'none other, joined, with computers of its own',
      { devices: alone, hub: joined, nodes: () => HttpResponse.json([{ name: 'n' }]) },
      true,
    ],
    ['the list not read', { devices: () => HttpResponse.error() }, false],
    ['the hub not read', { devices: alone, hub: () => HttpResponse.error() }, false],
    ['the computers not read', { devices: alone, hub: joined, nodes: () => HttpResponse.error() }, false],
  ])('%s: the last one that could allow another: %s', async (_, answers, last) => {
    expect((await settled(readStanding(daemon(answers))))?.value).toMatchObject({ name: 'Made-up phone', shared: false, last })
  })
})
