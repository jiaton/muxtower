import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it, vi } from 'vitest'
import { fakeHub, session } from '@/features/triggers/test/hub'
import { timer } from '@/features/triggers/test/timers'
import type { SettingView, Trigger } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import { testClient, wrapper } from '@/test/render'
import { server } from '@/test/server'
import { CONCIERGE_KEY, ConciergeRow } from './concierge-row'

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

const HELPER = session('helper', { role: 'concierge' })
const own = timer('own', {
  action: { kind: 'deliver', to: 'helper' },
  session_id: 'helper',
  origin: { kind: 'agent', session_id: 'helper', concierge: false },
})
const other = timer('other', { origin: { kind: 'agent', session_id: 'helper', concierge: true } })

/** The row on a hub with these timers, its switch drawn as a plain button. */
async function show({ triggers = [], level = 2, on = true }: { triggers?: Trigger[]; level?: number; on?: boolean }) {
  const hub = fakeHub('box', { triggers, level, sessions: [HELPER, session('builder')] })
  const set = vi.fn()
  const client = testClient()
  const Wrapper = wrapper(client)
  render(
    <Wrapper>
      <ConciergeRow daemonId={hub.id} view={{ key: CONCIERGE_KEY, value: on } as SettingView} change={{ set, busy: false }}>
        {(change) => <button onClick={() => change.set(CONCIERGE_KEY, !on)}>Switch</button>}
      </ConciergeRow>
    </Wrapper>,
  )
  await waitFor(() => expect(hub.reads()).toBeGreaterThan(0))
  return { hub, set, client }
}
const restart = () => screen.findByRole('button', { name: 'Restart' })
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
/** A stray Enter right after it opened, as the browser gives it to what has the focus. */
function enterIn(ask: HTMLElement) {
  expect(within(ask).getByRole('button', { name: 'Cancel' })).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'Enter', code: 'Enter' })
}

it('switched off with timers of its own and for others: says what becomes of them, then does it', async () => {
  const { set } = await show({ triggers: [own, other] })
  await waitFor(async () => expect(await restart()).toBeEnabled())
  press('Switch')
  const ask = screen.getByRole('alertdialog')
  expect(ask).toHaveTextContent('Its own timer ends. The one it set for another session goes on; see Triggers.')
  enterIn(ask)
  expect(set).not.toHaveBeenCalled()
  fireEvent.click(within(ask).getByRole('button', { name: /Turn off/ }))
  expect(set).toHaveBeenCalledWith(CONCIERGE_KEY, false)
})

it('without timers of its, it asks nothing', async () => {
  const { set } = await show({ triggers: [timer('a')] })
  await waitFor(async () => expect(await restart()).toBeEnabled())
  press('Switch')
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(set).toHaveBeenCalledWith(CONCIERGE_KEY, false)
})

it('an older hub: no Restart, and no question', async () => {
  const { set } = await show({ triggers: [own, other], level: 1 })
  await new Promise((r) => setTimeout(r, 50))
  expect(screen.queryByRole('button', { name: 'Restart' })).toBeNull()
  press('Switch')
  expect(set).toHaveBeenCalledWith(CONCIERGE_KEY, false)
})

it('off: no Restart, and switched on without a question', async () => {
  const { set } = await show({ triggers: [other], on: false })
  press('Switch')
  expect(screen.queryByRole('button', { name: 'Restart' })).toBeNull()
  expect(set).toHaveBeenCalledWith(CONCIERGE_KEY, true)
})

it('Restart asks once, sends the session that was seen, and a refusal stays in the question', async () => {
  const sent: unknown[] = []
  let refuse = true
  await show({})
  server.use(
    http.post('http://box.test/v1/concierge/restart', async ({ request }) => {
      sent.push(await request.json())
      return refuse
        ? HttpResponse.json({ detail: 'the new one did not start; the one before runs on' }, { status: 409 })
        : HttpResponse.json({ session_id: 'helper-2' })
    }),
  )
  await waitFor(async () => expect(await restart()).toBeEnabled())
  press('Restart')
  const ask = screen.getByRole('alertdialog')
  expect(ask).toHaveTextContent('A new conversation starts; the old one stays under Archived.')
  const confirm = within(ask).getByRole('button', { name: /^Restart/ })
  expect(confirm.querySelector('svg')).toBeNull() // words only: the arrow is the switch's way back to its default
  enterIn(ask)
  await new Promise((r) => setTimeout(r, 50))
  expect(sent).toEqual([])
  fireEvent.click(confirm)
  expect(await within(ask).findByText('the new one did not start; the one before runs on')).toBeInTheDocument()
  refuse = false
  fireEvent.click(confirm)
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
  expect(sent).toEqual([{ session_id: 'helper' }, { session_id: 'helper' }])
})

it('restarts the one that was seen when it asked, though another has come in its place since', async () => {
  const sent: unknown[] = []
  const { hub, client } = await show({})
  server.use(
    http.post('http://box.test/v1/concierge/restart', async ({ request }) => {
      sent.push(await request.json())
      return HttpResponse.json({ detail: 'another one runs by now' }, { status: 409 })
    }),
  )
  await waitFor(async () => expect(await restart()).toBeEnabled())
  press('Restart')
  const ask = screen.getByRole('alertdialog')
  act(() => void client.setQueryData(daemonKey(hub.id, 'sessions'), [session('helper-2', { role: 'concierge' }), session('builder')]))
  fireEvent.click(within(ask).getByRole('button', { name: /^Restart/ }))
  expect(await within(ask).findByText('another one runs by now')).toBeInTheDocument()
  expect(sent).toEqual([{ session_id: 'helper' }])
})
