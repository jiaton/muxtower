import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { markRejected, useDaemon, useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon, answered, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import type { EndedAccess, Standing } from '../api/end-access'
import { ForgetDialog } from './forget-dialog'

const m = vi.hoisted(() => ({ standing: vi.fn(), end: vi.fn(), push: vi.fn() }))
vi.mock('../api/end-access', async (actual) => ({
  ...(await actual<typeof import('../api/end-access')>()),
  readStanding: m.standing,
  endAccess: m.end,
}))
vi.mock('@/features/push/api/use-push', async (actual) => ({
  ...(await actual<typeof import('@/features/push/api/use-push')>()),
  dropPush: m.push,
}))

const KNOWN: Standing = { name: 'Made-up phone', refused: false, shared: false, last: false }
const closed = vi.fn()
let config: object
let steps: string[]

beforeEach(() => {
  config = {}
  steps = []
  closed.mockReset()
  m.standing.mockReset().mockResolvedValue(KNOWN)
  m.end.mockReset()
  m.push.mockReset().mockImplementation(async () => void steps.push(`push, ${entry() ? 'listed' : 'gone'}`))
  server.use(http.get('*/config.json', () => HttpResponse.json(config)))
})
afterEach(() => vi.useRealTimers())
const entry = () => useDaemonsStore.getState().daemons[0]

function Host({ id }: { id: string }) {
  const daemon = useDaemon(id)
  return daemon ? <ForgetDialog daemon={daemon} onClose={closed} /> : null
}
async function open(token: string | null = 'good', patch = {}) {
  const daemon = addDaemon(token)
  useDaemonsStore.getState().update(daemon.id, patch)
  const client = testClient()
  render(<Host id={daemon.id} />, { wrapper: wrapper(client) })
  await answered(client)
  return daemon
}
const said = () => screen.getByRole('alertdialog', { name: 'Forget box on this device?' })
const words = (text: string) => expect(said()).toHaveAccessibleDescription(text)
const button = (name: RegExp | string) => screen.getByRole('button', { name })
const press = (name: RegExp | string) => fireEvent.click(button(name))

const ORDINARY = 'This device loses its access to box. Pairing again needs a new code.'
const LAST = `${ORDINARY} No other device is listed there. Without one, box has to be unlocked at that computer before a device can pair again: Locked out.`
const SILENT =
  'box did not answer, so this device may still have access there. Try again, or forget it here and revoke “Made-up phone” from another paired device.'
const REFUSED = 'This device has no access to box. This only removes it from the list.'
const SHARED = 'All devices use the same token for box. This only removes it from this device; the token stays valid.'

it('ends the access, then drops push and the pairing; not to be cancelled meanwhile', async () => {
  const { id } = await open()
  words(ORDINARY)
  let answer: (result: EndedAccess) => void = () => undefined
  m.end.mockImplementation((_, { before }) => (before(), new Promise<EndedAccess>((resolve) => (answer = resolve))))
  press('Forget')
  expect(await screen.findByText('Ending access…')).toBeVisible()
  expect(button('Cancel')).toBeDisabled()
  expect(entry()).toMatchObject({ id, token: 'good', ending: { token: 'good' } })
  await act(async () => answer({ state: 'ended' }))
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(steps).toEqual(['push, listed'])
  expect(m.push).toHaveBeenCalledWith(id, 'good')
  expect(m.end.mock.calls[0]![1]).toMatchObject({ lastSeen: false })
})

it('push that never ends does not hold it', async () => {
  await open()
  m.push.mockReturnValue(new Promise(() => undefined))
  m.end.mockResolvedValue({ state: 'ended' })
  press('Forget')
  await waitFor(() => expect(entry()).toBeUndefined(), { timeout: 3_000 })
})

it('the last device: warned before, and then it goes', async () => {
  vi.useFakeTimers({ toFake: ['Date'] })
  m.standing.mockResolvedValue({ ...KNOWN, last: true })
  await open()
  words(LAST)
  expect(screen.getByRole('link', { name: 'Locked out' })).toHaveAttribute('href', expect.stringContaining('docs/security.md'))
  m.end.mockResolvedValue({ state: 'ended' })
  fireEvent.keyDown(said(), { key: 'Enter', code: 'Enter' })
  expect(m.end).not.toHaveBeenCalled()
  vi.setSystemTime(Date.now() + 1_000)
  press(/^Forget all the same/)
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end.mock.calls[0]![1]).toMatchObject({ lastSeen: true })
})

it.each([0, 999])('the warning came up by itself %s ms ago: a press then was on its way before it, and is told first', async (ago) => {
  vi.useFakeTimers({ toFake: ['Date'] })
  m.standing.mockResolvedValue({ ...KNOWN, last: true })
  await open()
  const order = () => screen.getByRole('button', { name: 'Cancel' }).parentElement!.className
  const before = order()
  vi.setSystemTime(Date.now() + ago)
  press(/^Forget all the same/)
  await waitFor(() => expect(order()).not.toBe(before)) // the action at the other side
  words(LAST)
  expect(m.end).not.toHaveBeenCalled()
  expect(entry()).toBeDefined()
  m.end.mockResolvedValue({ state: 'ended' })
  press(/^Forget all the same/)
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end.mock.calls.map(([, options]) => options.lastSeen)).toEqual([true])
})

it('become the last one meanwhile: warned first, a second press ends it', async () => {
  await open()
  m.end.mockResolvedValueOnce({ state: 'last', name: 'Made-up phone' })
  press('Forget')
  const again = await screen.findByRole('button', { name: /^Forget all the same/ })
  words(LAST)
  expect(entry()).toBeDefined()
  let answer: (result: EndedAccess) => void = () => undefined
  m.end.mockReset().mockReturnValue(new Promise<EndedAccess>((resolve) => (answer = resolve)))
  fireEvent.click(again)
  await screen.findByText('Ending access…')
  words(LAST) // still, while it runs
  await act(async () => answer({ state: 'ended' }))
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end.mock.calls.map(([, options]) => options.lastSeen)).toEqual([true])
})

it('no answer: Enter tries again', async () => {
  await open()
  m.end.mockResolvedValue({ state: 'silent', name: 'Made-up phone' })
  press('Forget')
  await screen.findByRole('button', { name: /^Try again/ })
  words(SILENT)
  expect(entry()).toBeDefined()
  m.end.mockResolvedValue({ state: 'ended' })
  fireEvent.keyDown(said(), { key: 'Enter', code: 'Enter' })
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end).toHaveBeenCalledTimes(2)
})

it('no answer: forgotten here anyway, asking nothing more', async () => {
  await open()
  m.end.mockResolvedValue({ state: 'silent' })
  press('Forget')
  press(await screen.findByRole('button', { name: 'Forget anyway' }).then(() => 'Forget anyway'))
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end).toHaveBeenCalledTimes(1)
  expect(steps).toEqual(['push, listed'])
})

it('no answer, and its name never known: said without one', async () => {
  m.standing.mockResolvedValue({ ...KNOWN, name: undefined })
  await open()
  m.end.mockResolvedValue({ state: 'silent' })
  press('Forget')
  await screen.findByRole('button', { name: /^Try again/ })
  words(
    'box did not answer, so this device may still have access there. Try again, or forget it here and revoke this device from another paired device.',
  )
})

it('no answer, then cancelled: kept, and a late refusal is shown as one', async () => {
  const { id } = await open()
  m.end.mockImplementation(async (_, { before }) => (before(), { state: 'silent', name: 'Made-up phone' }))
  press('Forget')
  await screen.findByRole('button', { name: /^Try again/ })
  press('Cancel')
  expect(closed).toHaveBeenCalled()
  act(() => markRejected(id, 'good'))
  expect(entry()).toMatchObject({ rejected: true })
})

it('refused while it says that nobody answered: it follows', async () => {
  const { id } = await open()
  m.end.mockResolvedValue({ state: 'silent', name: 'Made-up phone' }) // its time long over
  press('Forget')
  await screen.findByRole('button', { name: /^Try again/ })
  act(() => markRejected(id, 'good'))
  words(REFUSED)
  press('Forget')
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end).toHaveBeenCalledTimes(1)
})

it.each([
  ['never paired', null, {}],
  ['refused before', 'good', { rejected: true }],
])('%s: nothing to end', async (_, token, patch) => {
  await open(token, patch)
  words(REFUSED)
  press('Forget')
  await waitFor(() => expect(entry()).toBeUndefined())
  expect([m.standing, m.end].map((f) => f.mock.calls.length)).toEqual([0, 0])
})

it('refused as it is asked who it is: nothing to end', async () => {
  m.standing.mockResolvedValue({ ...KNOWN, name: undefined, refused: true })
  await open()
  words(REFUSED)
  press('Forget')
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(m.end).not.toHaveBeenCalled()
})

it.each([
  ['the shared token', SHARED, () => m.standing.mockResolvedValue({ ...KNOWN, name: 'shared', shared: true }), {}],
  [
    'a preset token',
    'The site you opened adds box by itself. It comes back when you reload.',
    () => (config = { daemons: [{ name: 'box', url: DAEMON_URL, token: 'good' }], acknowledge_public_tokens: true }),
    { preset: true },
  ],
])('%s stays: only its push is ended there, before the one here', async (_, text, given, patch) => {
  given()
  server.use(
    http.delete(`${DAEMON_URL}/v1/push/subscriptions/:id`, ({ params }) => {
      steps.push(`${String(params.id)} at the daemon`)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  await open('good', { pushSubscriptionId: 'sub-1', ...patch })
  words(text)
  press('Forget')
  await waitFor(() => expect(entry()).toBeUndefined())
  expect(steps).toEqual(['sub-1 at the daemon', 'push, listed'])
  expect(m.end).not.toHaveBeenCalled()
})

it('a token of its own where the site had one: ended like any other', async () => {
  config = { daemons: [{ name: 'box', url: DAEMON_URL, token: 'the site’s' }], acknowledge_public_tokens: true }
  await open('good', { preset: true })
  words(ORDINARY)
})

it('paired anew meanwhile: that pairing stays', async () => {
  const { id } = await open()
  m.end.mockImplementation(async () => {
    useDaemonsStore.getState().add({ name: 'box', url: DAEMON_URL, token: 'new' })
    return { state: 'ended' }
  })
  press('Forget')
  await waitFor(() => expect(closed).toHaveBeenCalled())
  expect(entry()).toMatchObject({ id, token: 'new' })
})
