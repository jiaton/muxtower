// Two windows of one browser and the pairings stored in it, on the app itself (the demo starts its own anew at each
// visit). Every address is made up and answered here: no request leaves the page's own dev server.
import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test'
import { COLD_LOAD_MS } from './demo'

const KEY = 'muxtower.daemons'
const HUB = { id: 'hub', name: 'hub', url: 'https://hub.invalid', token: 'hub-token' }
const OLD = { id: 'old', name: 'old-box', url: 'https://old-box.invalid', token: 'old-token' }
const CORS = {
  'access-control-allow-origin': '*',
  'access-control-allow-headers': 'authorization, content-type',
  'access-control-allow-methods': 'GET, POST, PUT, PATCH, DELETE',
  'access-control-expose-headers': 'x-muxtower-auth',
}

function answer(route: Route) {
  const url = new URL(route.request().url())
  if (url.hostname === '127.0.0.1') {
    if (url.pathname.startsWith('/v1/') || url.pathname === '/config.json') return route.fulfill({ status: 404, body: '' })
    return route.continue()
  }
  if (!url.hostname.endsWith('.invalid')) return route.abort()
  const name = url.hostname.replace('.invalid', '')
  const json = (body: unknown, status = 200) => route.fulfill({ status, json: body, headers: CORS })
  if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS })
  if (route.request().method() === 'DELETE' && url.pathname === '/v1/devices/This%20browser')
    return route.fulfill({ status: 204, headers: CORS })
  if (url.pathname === '/v1/me') return json({ daemon_name: name, token_name: 'This browser', version: 'test' })
  if (url.pathname === '/v1/sessions' || url.pathname === '/v1/nodes') return json([])
  if (url.pathname === '/v1/pair/claim') return json({ token: `${name}-token`, daemon_name: name, device_name: 'This browser' })
  return json({ detail: 'not here' }, 404)
}

const stored = (page: Page) => page.evaluate((key) => localStorage.getItem(key)!, KEY)
const settings = async (page: Page) => {
  await page.goto('/settings/device')
  await expect(page.getByRole('button', { name: 'Forget hub on this device' })).toBeVisible({ timeout: COLD_LOAD_MS })
}

/** Both windows open on the same two pairings. */
async function twoWindows(context: BrowserContext) {
  test.setTimeout(30_000 + 3 * COLD_LOAD_MS)
  await context.route('**', answer)
  await context.routeWebSocket(/.*\.invalid/, (ws) => void ws.close())
  const here = await context.newPage()
  await here.goto('/config.json') // the app's origin, before the app has read anything
  await here.evaluate(([key, value]) => localStorage.setItem(key, value), [
    KEY,
    JSON.stringify({ state: { daemons: [HUB, OLD], pushPrompted: true }, version: 1 }),
  ] as const)
  await settings(here)
  const other = await context.newPage()
  await settings(other)
  return { here, other }
}

/** The other window writes its list by itself: the hub refuses its token there. */
async function writes(other: Page) {
  await other.route(`${HUB.url}/**`, (route) =>
    route.fulfill({ status: 401, json: { detail: 'no' }, headers: { ...CORS, 'x-muxtower-auth': 'invalid-credentials' } }),
  )
  await other.bringToFront()
  await expect
    .poll(async () => {
      await other.evaluate(() => window.dispatchEvent(new Event('focus')))
      return (JSON.parse(await stored(other)) as { state: { daemons: { id: string; rejected?: boolean }[] } }).state.daemons.find(
        (d) => d.id === 'hub',
      )?.rejected
    })
    .toBe(true)
}

test('a pairing added in one window is kept when the other one writes its list', async ({ context }) => {
  const { here, other } = await twoWindows(context)
  await here.goto('/pair#u=https://new-box.invalid&c=ABCD-1234')
  await here.getByRole('button', { name: /^Pair/ }).click({ timeout: COLD_LOAD_MS })
  await expect.poll(() => stored(here)).toContain('new-box-token')
  await writes(other)
  expect(await stored(here)).toContain('new-box-token')
  await other.close() // the hub refuses it alone, which a real one would not
  await settings(here)
  await expect(here.getByRole('button', { name: 'Forget new-box on this device' })).toBeVisible()
})

test('a pairing forgotten in one window stays gone when the other one writes its list', async ({ context }) => {
  const { here, other } = await twoWindows(context)
  await here.getByRole('button', { name: 'Forget old-box on this device' }).click()
  await here.getByRole('button', { name: 'Forget', exact: true }).last().click()
  await expect.poll(() => stored(here)).not.toContain('old-token')
  await writes(other)
  expect(await stored(here)).not.toContain('old-token')
  await other.close() // the hub refuses it alone, which a real one would not
  await settings(here)
  await expect(here.getByRole('button', { name: 'Forget old-box on this device' })).toHaveCount(0)
})

test('a window takes over the other one’s change at once; open on a daemon that goes, it stays and asks it nothing more', async ({
  context,
}) => {
  const { here, other } = await twoWindows(context)
  const said: string[] = []
  for (const page of [here, other]) {
    page.on('console', (message) => said.push(message.text()))
    page.on('pageerror', (error) => said.push(`error: ${error.message}`))
  }
  await here.goto('/pair#u=https://new-box.invalid&c=ABCD-1234')
  await here.getByRole('button', { name: /^Pair/ }).click({ timeout: COLD_LOAD_MS })
  await expect(other.getByRole('button', { name: 'Forget new-box on this device' })).toBeVisible()
  await other.goto('/d/old/s/one')
  const page = other.getByText('This session is not here any more')
  await expect(page).toBeVisible({ timeout: COLD_LOAD_MS })
  await settings(here)
  await here.getByRole('button', { name: 'Forget old-box on this device' }).click()
  await here.getByRole('button', { name: 'Forget', exact: true }).last().click()
  await expect.poll(() => other.evaluate(() => localStorage.getItem('muxtower.daemons')!.includes('old-token'))).toBe(false)
  await other.waitForTimeout(500) // what it had already asked
  const asked: string[] = []
  other.on('request', (request) => void asked.push(new URL(request.url()).hostname))
  await other.evaluate(() => window.dispatchEvent(new Event('focus'))) // what the page shows is asked for again
  await expect.poll(() => asked).toContain('hub.invalid')
  expect(asked).not.toContain('old-box.invalid')
  await expect(page).toBeVisible()
  expect(said.filter((text) => text.startsWith('error: '))).toEqual([])
  expect(said.some((text) => text.includes('-token'))).toBe(false)
})

const ROUNDS = 20

/** Two pages with the store alone, each counting its writes that change the list. */
async function twoStores(context: BrowserContext) {
  test.setTimeout(60_000 + COLD_LOAD_MS)
  await context.route('**', answer)
  const pages = [await context.newPage(), await context.newPage()] as const
  for (const page of pages) {
    await page.goto('/config.json')
    await page.evaluate(async (key) => {
      const set = Storage.prototype.setItem
      const w = window as unknown as { writes: number; pairings: unknown }
      w.writes = 0
      Storage.prototype.setItem = function (name, value) {
        if (name === key && this.getItem(name) !== value) w.writes++
        set.call(this, name, value)
      }
      w.pairings = ((await import(/* @vite-ignore */ String('/src/lib/daemons/store.ts'))) as { useDaemonsStore: unknown }).useDaemonsStore
    }, KEY)
  }
  return pages
}

/** At the same moment (a time both wait for): this window pairs `add` and forgets `forget`. */
const act = (page: Page, at: number, add?: string, forget?: string) =>
  page.evaluate(
    ([at, add, forget]) => {
      type Store = { getState: () => { add: (d: object) => void; remove: (id: string) => void; daemons: { id: string; name: string }[] } }
      const { getState } = (window as unknown as { pairings: Store }).pairings
      while (Date.now() < at!);
      if (add) getState().add({ name: add, url: `https://${add}.invalid`, token: `${add}-token` })
      if (forget) getState().remove(getState().daemons.find((d) => d.name === forget)!.id)
    },
    [at, add, forget] as const,
  )
const names = (page: Page) =>
  page.evaluate((key) => {
    const w = window as unknown as { writes: number; pairings: { getState: () => { daemons: { name: string }[] } } }
    const stored = JSON.parse(localStorage.getItem(key) ?? '{"state":{"daemons":[]}}') as { state: { daemons: { name: string }[] } }
    return { shown: w.pairings.getState().daemons.map((d) => d.name), stored: stored.state.daemons.map((d) => d.name), writes: w.writes }
  }, KEY)

test('two windows that write at the same moment lose neither change, and stop writing', async ({ context }) => {
  const [here, other] = await twoStores(context)
  const all: string[] = []
  for (let i = 0; i < ROUNDS; i++) {
    const at = Date.now() + 100
    await Promise.all([act(here, at, `a${i}`), act(other, at, `b${i}`)])
    all.push(`a${i}`, `b${i}`)
    for (const page of [here, other])
      await expect.poll(async () => (await names(page)).shown.toSorted(), { message: `round ${i}` }).toEqual(all.toSorted())
  }
  // One adds while the other forgets another pairing.
  const at = Date.now() + 100
  await Promise.all([act(here, at, 'last'), act(other, at, undefined, 'a0')])
  const end = [...all.slice(1), 'last'].toSorted()
  for (const page of [here, other]) await expect.poll(async () => (await names(page)).shown.toSorted()).toEqual(end)
  await here.waitForTimeout(300) // time for an answer to an answer, were there one
  const [a, b] = [await names(here), await names(other)]
  expect(a.stored).toEqual(b.stored)
  expect(a.shown).toEqual(a.stored)
  expect(b.shown).toEqual(b.stored)
  const changes = 2 * ROUNDS + 2
  test.info().annotations.push({ type: 'writes', description: `${a.writes + b.writes} for ${changes} changes` })
  expect(a.writes + b.writes).toBeGreaterThanOrEqual(changes)
  expect(a.writes + b.writes).toBeLessThanOrEqual(2 * changes)
})
