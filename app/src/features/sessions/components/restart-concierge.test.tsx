import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it } from 'vitest'
import { setAllTriggers } from '@/features/triggers/api/session-index'
import { wholeSession } from '@/fixtures/session'
import type { Session } from '@/lib/api/types'
import { emptyDraft, forgetAttachments, saveAttachments } from '@/lib/attachment-drafts'
import { useFallback } from '@/lib/daemons/fallback'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { SessionActionsMenu } from './session-actions-menu'
import { SessionListRow } from './session-list-row'

beforeEach(() => {
  setAllTriggers(null)
  useFallback.setState({ down: {} })
  forgetAttachments(() => true)
})

const plain = wholeSession({ id: 'helper', name: 'Concierge', cwd: '/srv/helper', state: 'idle', role: 'concierge' })
const CONCIERGE = { ...plain, capabilities: { ...plain.capabilities, fresh_start: true, archive: false } }

/** The session's row, or the "⋯" of its page, on a hub whose concierge can be restarted (`places`). */
async function show(where: 'row' | 'page', { session = CONCIERGE, places = true }: { session?: Session; places?: boolean } = {}) {
  const daemon = addDaemon()
  setAllTriggers({
    shown: true,
    known: true,
    hubs: [{ daemon, timers: true, places, isPending: false, error: null }],
    entries: [],
    index: new Map(),
  })
  const root = createRootRoute({
    component: () =>
      where === 'row' ? (
        <SessionListRow entry={{ key: `${daemon.id}/${session.id}`, daemon, session }} />
      ) : (
        <SessionActionsMenu daemonId={daemon.id} session={session} />
      ),
  })
  const router = createRouter({ routeTree: root, history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await screen.findByRole(where === 'row' ? 'link' : 'button')
  return daemon
}

const byKeyboard = (button: HTMLElement) => fireEvent.keyDown(button, { key: 'Enter' })
/** Each way to the menu. A long press reaches the page as the same event as a right click, from a finger. */
const WAYS = {
  'a right click on its row': async (session?: Session) => {
    await show('row', { session })
    fireEvent.contextMenu(screen.getByRole('link'), { clientX: 40, clientY: 12 })
  },
  'a long press on its row': async (session?: Session) => {
    await show('row', { session })
    const row = screen.getByRole('link')
    fireEvent.pointerDown(row, { pointerType: 'touch', clientX: 40, clientY: 30 })
    fireEvent.contextMenu(row, { clientX: 40, clientY: 30 })
    fireEvent.pointerUp(row, { pointerType: 'touch' })
  },
  'the ⋯ of its page': async (session?: Session) => {
    await show('page', { session })
    byKeyboard(screen.getByRole('button', { name: 'More actions' }))
  },
}
const entry = () => screen.queryByRole('menuitem', { name: /^Restart…/ })
const item = (name: RegExp) => screen.queryByRole('menuitem', { name })

describe.each(Object.entries(WAYS))('%s', (_, open) => {
  it('offers Restart for the Concierge, and asks first, on Cancel', async () => {
    await open()
    await screen.findByRole('menu')
    expect(entry()).toHaveTextContent('New conversation; timers and watched sessions kept')
    // What it takes the place of, and what would change nothing for it.
    expect(item(/^Fresh start/)).toBeNull()
    expect(item(/^(Pin|Unpin)/)).toBeNull()
    fireEvent.click(entry()!)
    const ask = await screen.findByRole('alertdialog', { name: 'Restart the Concierge?' })
    await waitFor(() => expect(within(ask).getByRole('button', { name: 'Cancel' })).toHaveFocus())
  })

  it('not for another session', async () => {
    await open({ ...CONCIERGE, role: null })
    await screen.findByRole('menu')
    expect(entry()).toBeNull()
    expect(item(/^Fresh start/)).toBeInTheDocument()
    expect(item(/^Pin to the top/)).toBeInTheDocument()
  })
})

const levels = () => screen.getAllByRole('menuitemradio').map((level) => level.textContent)

it('its notifications say what is pushed of it', async () => {
  await WAYS['the ⋯ of its page']()
  await screen.findByRole('menu')
  expect(levels()).toEqual([
    'AllWhen it needs you, and its finished timers',
    'Only when it needs meWhen it cannot go on without you',
    'OffOnly muxtower’s own notices about it',
  ])
})

it('another session’s notifications say what they always did', async () => {
  await WAYS['the ⋯ of its page']({ ...CONCIERGE, role: null })
  await screen.findByRole('menu')
  expect(levels()).toEqual([
    'AllPrompts and every finished turn',
    'Only when it needs mePrompts, approvals and questions only',
    'OffOnly muxtower’s own notices about it',
  ])
})

it('not once it is archived', async () => {
  await show('page', { session: { ...CONCIERGE, archived_at: '2026-11-04T10:00:00Z' } })
  byKeyboard(screen.getByRole('button', { name: 'More actions' }))
  await screen.findByRole('menu')
  expect(entry()).toBeNull()
})

it('not on a hub too old for it: Fresh start is still there', async () => {
  await show('page', { places: false })
  byKeyboard(screen.getByRole('button', { name: 'More actions' }))
  await screen.findByRole('menu')
  expect(entry()).toBeNull()
  expect(item(/^Fresh start/)).toBeInTheDocument()
})

it('its hub does not answer: shown, not offered', async () => {
  const daemon = await show('page')
  useFallback.setState({ down: { [daemon.id]: 1 } })
  byKeyboard(screen.getByRole('button', { name: 'More actions' }))
  await screen.findByRole('menu')
  expect(entry()).toHaveAttribute('aria-disabled', 'true')
  expect(entry()).toHaveTextContent('Its hub does not answer now')
  expect(item(/^Fresh start/)).toBeNull()
})

it('sends the session that was seen; refused, the hub’s words stand in the question', async () => {
  const sent: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/concierge/restart`, async ({ request }) => {
      sent.push(await request.json())
      return HttpResponse.json({ detail: 'a new concierge did not start, so the one before runs on' }, { status: 409 })
    }),
  )
  await WAYS['the ⋯ of its page']()
  await screen.findByRole('menu')
  fireEvent.click(entry()!)
  const ask = await screen.findByRole('alertdialog')
  fireEvent.click(within(ask).getByRole('button', { name: 'Restart' }))
  expect(await within(ask).findByText('a new concierge did not start, so the one before runs on')).toBeInTheDocument()
  expect(sent).toEqual([{ session_id: 'helper' }])
})

const ASKED =
  'A new conversation starts; the old one stays under Archived. Its timers and the sessions it watches are kept. What it is working on now is cut off.'

it.each([
  ['a file attached and not sent: says that it is dropped', 'helper', `${ASKED} The files attached to your unsent message are dropped.`],
  ['none in its own box (another session’s has one): the question as it always is', 'builder', ASKED],
])('%s', async (_, holder, words) => {
  const daemon = await show('page')
  const file = new File(['made up'], 'notes.txt')
  saveAttachments(`${daemon.id}/${holder}`, { ...emptyDraft(), files: [{ key: 'f1', file, status: 'ready', sent: file.size }] })
  byKeyboard(screen.getByRole('button', { name: 'More actions' }))
  await screen.findByRole('menu')
  fireEvent.click(entry()!)
  expect(await screen.findByRole('alertdialog')).toHaveAccessibleDescription(words)
})
