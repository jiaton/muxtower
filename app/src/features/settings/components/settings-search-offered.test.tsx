import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useInstallStore } from '@/features/install/store'
import { claude, fakeHub } from '@/features/plan-usage/test/hub'
import { useDaemonsStore } from '@/lib/daemons/store'
import { answered, testClient, wrapper } from '@/test/render'
import { APP_LAYOUT } from '../model/app-layout'
import { DEVICE_SPECS, deviceRow } from '../model/device-rows'
import { pageModel } from '../model/page-model'
import { PANELS, PANEL_IDS } from '../panels/registry'
import { SettingsSearch } from './settings-search'

// What draws nothing now is not found: the search and the page ask the same conditions.
vi.mock('@tanstack/react-router', async (actual) => ({
  ...(await actual<typeof import('@tanstack/react-router')>()),
  useNavigate: () => () => undefined,
  Link: ({ children }: { children?: ReactNode }) => <a href="/">{children}</a>,
}))

const categories = pageModel({ machine: 'hub', layout: APP_LAYOUT, settings: [] }, DEVICE_SPECS, PANEL_IDS)

async function open() {
  const client = testClient()
  render(<SettingsSearch categories={categories}>{null}</SettingsSearch>, { wrapper: wrapper(client) })
  await answered(client)
}
const finds = (query: string) => {
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: query } })
  return screen.queryAllByRole('listitem').map((li) => li.querySelector('span span')!.textContent)
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  useDaemonsStore.setState({ daemons: [] })
  useInstallStore.setState({ prompt: null, installed: false })
})
afterEach(() => vi.unstubAllGlobals())

it('plan usage on: its threshold and its accounts are found; off: the accounts only, which say so', async () => {
  const hub = fakeHub({ enabled: true, accounts: [claude()] })
  await open()
  expect(finds('highlight from')).toEqual(['Highlight from'])
  expect(finds('subscriptions')).toEqual(['Accounts'])
  hub.usage = { ...hub.usage, enabled: false }
  cleanup()
  await open()
  expect(finds('highlight from')).toEqual([])
  expect(finds('subscriptions')).toEqual(['Accounts'])
})

it('neither is found while the hub has not said, or cannot', async () => {
  const { http, HttpResponse } = await import('msw')
  const { DAEMON_URL, server } = await import('@/test/server')
  fakeHub({ enabled: true, accounts: [] })
  let answer = () => {}
  const held = new Promise<void>((resolve) => (answer = resolve))
  server.use(
    http.get(`${DAEMON_URL}/v1/plan-usage`, async () => {
      await held
      return HttpResponse.json({ detail: 'Not Found' }, { status: 404 })
    }),
  )
  const client = testClient()
  render(<SettingsSearch categories={categories}>{null}</SettingsSearch>, { wrapper: wrapper(client) })
  expect([finds('highlight from'), finds('subscriptions')]).toEqual([[], []])
  act(answer)
  await answered(client)
  expect([finds('highlight from'), finds('subscriptions')]).toEqual([[], []])
})

it('installing the app is found only where this browser has something to say about it', async () => {
  fakeHub({ enabled: true, accounts: [] })
  await open()
  expect(finds('install')).toEqual([])
  act(() => useInstallStore.setState({ installed: true })) // "Installed. Open it from the home screen."
  expect(finds('install')).toEqual(['Install the app'])
})

it('on a phone, which never has room for them, the session tabs are neither found nor drawn; on a tablet they are', async () => {
  const Row = deviceRow('device.session_tabs')!.Row
  for (const there of [false, true]) {
    const large = (query: string) => query.includes('min-device-width') && there
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query.includes('coarse') || large(query),
      addEventListener() {},
      removeEventListener() {},
    }))
    await open()
    expect(finds('pinned sessions as tabs')).toEqual(there ? ['Pinned sessions as tabs'] : [])
    cleanup()
    expect(render(<Row />).container.textContent === '').toBe(!there)
    cleanup()
  }
})

it("without a hub, a hub's panels are not found; this device's own rows and panels are", async () => {
  await open()
  for (const p of PANELS.filter((p) => p.hub || p.hubs)) expect(finds(p.title)).not.toContain(p.title)
  expect(finds('microphone')).toEqual(['Microphone'])
  expect(finds('pair add forget')).toEqual(['Daemons'])
})

it('what is not found without a hub is what draws nothing, but for what the config file sets', async () => {
  const client = testClient()
  const Wrapper = wrapper(client)
  for (const { id, title, Component } of PANELS.filter((p) => p.hub || p.hubs)) {
    const { container, unmount } = render(<Component hubs={[]} />, { wrapper: Wrapper })
    if (id === 'locked') expect(container).toHaveTextContent('none of these settings')
    else expect(container.textContent, title).toBe('')
    unmount()
  }
  const { Row } = deviceRow('device.plan_threshold')!
  expect(render(<Row />, { wrapper: Wrapper }).container).toBeEmptyDOMElement()
})
