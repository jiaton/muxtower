// Pairing an address again: the new pairing takes over this browser's push, then the one before is ended.
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { EndedAccess, Standing } from './end-access'
import { claimTargets } from './use-pairing'

const m = vi.hoisted(() => ({ standing: vi.fn(), end: vi.fn(), renew: vi.fn(), support: vi.fn() }))
vi.mock('./end-access', async (actual) => ({
  ...(await actual<typeof import('./end-access')>()),
  readStanding: m.standing,
  endAccess: m.end,
}))
vi.mock('@/features/push/api/use-push', async (actual) => ({
  ...(await actual<typeof import('@/features/push/api/use-push')>()),
  renewSubscription: m.renew,
  pushSupport: m.support,
}))

let config: object
let steps: string[]
const entry = () => useDaemonsStore.getState().daemons[0]!
const pairAgain = async () => {
  const [outcome] = await claimTargets([{ url: DAEMON_URL, code: 'TEST-CODE' }], 'Phone')
  expect(outcome).toEqual({ ok: true, message: 'Paired' })
}
const quiet = () => new Promise((done) => setTimeout(done, 50))

beforeEach(() => {
  config = {}
  steps = []
  useDaemonsStore.setState({ daemons: [] })
  m.support.mockReset().mockReturnValue('ok')
  m.standing.mockReset().mockResolvedValue({ name: 'Old phone', refused: false, shared: false, last: false } satisfies Standing)
  m.renew.mockReset().mockImplementation(async () => void steps.push(`push, with ${entry().token}`))
  m.end.mockReset().mockImplementation(async (old: { token: string }, { before }): Promise<EndedAccess> => {
    await quiet()
    before('Old phone')
    steps.push(
      `end ${old.token}, noted ${entry()
        .older?.map((o) => o.name)
        .join()}`,
    )
    return { state: 'ended' }
  })
  server.use(
    http.get('*/config.json', () => HttpResponse.json(config)),
    http.post(`${DAEMON_URL}/v1/pair/claim`, () => HttpResponse.json({ device_name: 'Phone-2', token: 'new', daemon_name: 'box' })),
  )
})

describe('pairing the same address again', () => {
  it('push is saved with the new token, then the old device ends; noted before, and not after', async () => {
    const { id } = addDaemon('old')
    await pairAgain()
    expect(entry()).toMatchObject({ id, token: 'new', older: [{ at: expect.any(Number) }] })
    expect(JSON.stringify(entry())).not.toContain('"old"') // no token in the note
    await vi.waitFor(() => expect(entry().older).toBeUndefined())
    expect(steps).toEqual(['push, with new', 'end old, noted Old phone'])
    expect(m.end.mock.calls[0]![1]).toMatchObject({ lastSeen: true })
  })

  it('"Paired" does not wait for it', async () => {
    addDaemon('old')
    m.renew.mockReturnValue(new Promise(() => undefined))
    await pairAgain()
    await quiet()
    expect(m.end).not.toHaveBeenCalled()
    expect(entry().older).toHaveLength(1)
  })

  it('push not saved: the old device stays, and is noted by its name', async () => {
    addDaemon('old')
    m.renew.mockRejectedValue(new Error('no'))
    await pairAgain()
    await vi.waitFor(() => expect(entry().older).toEqual([{ at: expect.any(Number), name: 'Old phone' }]))
    await quiet()
    expect(m.end).not.toHaveBeenCalled()
  })

  it('no push in this browser: the old device ends all the same', async () => {
    addDaemon('old')
    m.support.mockReturnValue('unsupported')
    await pairAgain()
    await vi.waitFor(() => expect(entry().older).toBeUndefined())
    expect(steps).toEqual(['end old, noted Old phone'])
  })

  it('not known whether it ended: the note stays, with its name', async () => {
    addDaemon('old')
    m.end.mockResolvedValue({ state: 'silent', name: 'Old phone' })
    await pairAgain()
    await vi.waitFor(() => expect(entry().older?.[0]?.name).toBe('Old phone'))
  })

  it.each([
    ['never paired', null, {}],
    ['refused before', 'old', { rejected: true }],
    ['the same token', 'new', {}],
  ])('%s: nothing to end nor to note, and push is saved', async (_, token, patch) => {
    const { id } = addDaemon(token)
    useDaemonsStore.getState().update(id, patch)
    await pairAgain()
    expect(entry().older).toBeUndefined()
    expect(entry().rejected).toBeFalsy()
    await vi.waitFor(() => expect(steps).toEqual(['push, with new']))
    await quiet()
    expect(m.end).not.toHaveBeenCalled()
  })

  it('an address new to this browser: only added', async () => {
    await pairAgain()
    await quiet()
    expect([steps, entry().older]).toEqual([[], undefined])
  })

  it('the shared token: it stays, and no note', async () => {
    addDaemon('old')
    m.end.mockResolvedValue({ state: 'shared' })
    await pairAgain()
    await vi.waitFor(() => expect(entry().older).toBeUndefined())
  })

  const shipped = (token: string) => ({ daemons: [{ name: 'box', url: DAEMON_URL, token }], acknowledge_public_tokens: true })
  it('the site’s token stays; the pairing is this device’s own then', async () => {
    config = shipped('old')
    useDaemonsStore.getState().update(addDaemon('old').id, { preset: true })
    await pairAgain()
    expect(entry().preset).toBe(false)
    await vi.waitFor(() => expect(entry().older).toBeUndefined())
    await quiet()
    expect(m.end).not.toHaveBeenCalled()
  })

  it('marked as the site’s, with one of its own: ended', async () => {
    config = shipped('the site’s')
    useDaemonsStore.getState().update(addDaemon('old').id, { preset: true })
    await pairAgain()
    await vi.waitFor(() => expect(steps).toContain('end old, noted Old phone'))
  })

  it('marked as the site’s, and the site does not say which: left alone, and noted', async () => {
    useDaemonsStore.getState().update(addDaemon('old').id, { preset: true })
    await pairAgain()
    await vi.waitFor(() => expect(entry().older?.[0]?.name).toBe('Old phone'))
    expect(m.end).not.toHaveBeenCalled()
  })

  it('twice: each one before is noted by itself', async () => {
    addDaemon('first')
    m.end.mockResolvedValue({ state: 'silent', name: 'Old phone' })
    await pairAgain()
    await vi.waitFor(() => expect(entry().older?.[0]?.name).toBe('Old phone'))
    server.use(http.post(`${DAEMON_URL}/v1/pair/claim`, () => HttpResponse.json({ device_name: 'x', token: 'newer', daemon_name: 'box' })))
    await new Promise((done) => setTimeout(done, 5))
    m.end.mockImplementation(async () => (await quiet(), { state: 'ended' }))
    await pairAgain()
    expect(entry().older).toHaveLength(2)
    await vi.waitFor(() => expect(entry().older).toEqual([{ at: expect.any(Number), name: 'Old phone' }]))
  })
})
