import { render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Firing } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { server } from '@/test/server'
import { fakeHub } from '../test/hub'
import { at, NOW } from '../test/timers'
import { FiringLog } from './firing-log'

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => vi.useRealTimers())

const firing = (id: number, when: Date, more: Partial<Firing> = {}): Firing => ({
  id, trigger_id: 'price-alert', at: when.toISOString(), outcome: 'delivered', via: 'webhook', bytes: 20, ...more,
}) // prettier-ignore

function show(firings: Firing[]) {
  const hub = fakeHub('box')
  server.use(http.get('http://box.test/v1/triggers/:id/firings', () => HttpResponse.json(firings)))
  const Wrapper = wrapper()
  render(<Wrapper><FiringLog daemonId={hub.id} triggerId="price-alert" /></Wrapper>) // prettier-ignore
}

it('the history of one from outside says its times as a timer’s runs do', async () => {
  show([firing(1, at(10, 18, 28)), firing(2, at(13, 31, 29), { outcome: 'filtered' }), firing(3, at(14, 2))])
  const list = await screen.findByRole('list', { name: 'Firings' })
  expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'Deliveredwebhook14:02',
    'Filteredwebhookyesterday 13:31',
    'DeliveredwebhookMon 10:18',
  ]) // prettier-ignore
  expect(screen.queryByText(/at most/)).toBeNull() // these are all
})

it('says that older ones are left out', async () => {
  show(Array.from({ length: 60 }, (_, i) => firing(i + 1, at(9, i))))
  expect(await screen.findByText('The last 50 at most.')).toBeInTheDocument()
  expect(screen.getAllByRole('listitem')).toHaveLength(50)
})
