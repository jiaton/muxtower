import { act, fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useDevices } from '@/features/daemons/api/use-daemon-me'
import { useDaemonsStore } from '@/lib/daemons/store'
import { addDaemon, answered, testClient, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { OLDER_QUIET_MS, OlderPairings } from './older-pairings'

const NOTE = 'The older pairing “Old phone” may still have access: revoke it under Machines › Phones and browsers.'
const older = () => useDaemonsStore.getState().daemons[0]!.older
function noted(name: string | undefined, ago = 0) {
  const { id } = addDaemon('new')
  useDaemonsStore.getState().update(id, { older: [{ at: Date.now() - ago, ...(name ? { name } : {}) }] })
  return id
}
beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] }))
afterEach(() => vi.useRealTimers())

it('is said only once its end is overdue, until dismissed', () => {
  render(<OlderPairings daemonId={noted('Old phone')} />, { wrapper: wrapper() })
  act(() => vi.advanceTimersByTime(OLDER_QUIET_MS - 1_000))
  expect(screen.queryByText(NOTE)).toBeNull()
  act(() => vi.advanceTimersByTime(1_000))
  expect(screen.getByText(NOTE)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  expect(screen.queryByText(NOTE)).toBeNull()
  expect(older()).toBeUndefined()
})

it('its name not known: said without one', () => {
  render(<OlderPairings daemonId={noted(undefined, OLDER_QUIET_MS)} />, { wrapper: wrapper() })
  expect(
    screen.getByText('An older pairing of this device may still have access: revoke it under Machines › Phones and browsers.'),
  ).toBeVisible()
})

const device = (name: string, current = false) => ({ name, current, created_at: '2026-01-01T00:00:00Z', last_used_at: null })
it.each([
  ['no longer listed: it goes by itself', 'Old phone', [device('Phone', true)], 0],
  ['still listed: it stays', 'Old phone', [device('Phone', true), device('Old phone')], 1],
  ['a list without this device says nothing', 'Old phone', [], 1],
  ['one of no known name stays', undefined, [device('Phone', true)], 1],
])('the devices, read anyway: %s', async (_, name, list, left) => {
  server.use(http.get(`${DAEMON_URL}/v1/devices`, () => HttpResponse.json(list)))
  const id = noted(name)
  const Reads = () => (useDevices(id, true), null)
  const client = testClient()
  vi.useRealTimers()
  render(<Reads />, { wrapper: wrapper(client) })
  await answered(client)
  expect(older() ?? []).toHaveLength(left)
})
