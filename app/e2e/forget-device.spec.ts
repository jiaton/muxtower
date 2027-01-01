// Forget on this device, and pairing the same address again, on the app itself: a made-up daemon that ends a token as the real one does (its streams closed,
// then every request refused), and two windows that share the pairing. Nobody is ever shown "removed" for an end asked
// for here. Every address is made up and answered here.
import { expect, test, type BrowserContext, type Page, type Route, type WebSocketRoute } from '@playwright/test'
import { COLD_LOAD_MS } from './demo'

const KEY = 'muxtower.daemons'
const LONG = 'a-rather-long-name-of-a-made-up-box-in-the-basement'
const CORS = {
  'access-control-allow-origin': '*',
  'access-control-allow-headers': 'authorization, content-type',
  'access-control-allow-methods': 'GET, POST, PUT, PATCH, DELETE',
  'access-control-expose-headers': 'x-muxtower-auth',
}

interface Made {
  revoke: 'answers' | 'slow' | 'silent'
  devices: string[]
  ended: boolean
  asked: string[]
  /** The token each end was asked with. */
  endedWith: (string | undefined)[]
}

/** A daemon and its one pairing, in the windows asked for, each on its row in Settings. */
async function setUp(context: BrowserContext, { name = 'box', windows = 1 } = {}) {
  test.setTimeout(40_000 + (1 + windows) * COLD_LOAD_MS)
  const made: Made = { revoke: 'answers', devices: ['laptop'], ended: false, asked: [], endedWith: [] }
  const open = new Set<WebSocketRoute>()
  let first: WebSocketRoute[] | undefined // the streams of the token before, once paired again
  await context.route('**', async (route: Route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.hostname === '127.0.0.1') {
      if (url.pathname.startsWith('/v1/') || url.pathname === '/config.json') return route.fulfill({ status: 404, body: '' })
      return route.continue()
    }
    if (url.hostname !== 'box.invalid') return route.abort()
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: CORS })
    const json = (body: unknown, status = 200, headers = {}) => route.fulfill({ status, json: body, headers: { ...CORS, ...headers } })
    made.asked.push(`${request.method()} ${url.pathname}`)
    const bearer = request.headers().authorization
    if (url.pathname === '/v1/pair/claim') {
      first = [...open]
      return json({ device_name: 'This browser-2', token: 'second-made-up-token', daemon_name: name })
    }
    const again = bearer === 'Bearer second-made-up-token'
    if (made.ended && !again) return json({ detail: 'no' }, 401, { 'x-muxtower-auth': 'invalid-credentials' })
    if (request.method() === 'DELETE') {
      if (made.revoke === 'silent') return // no answer, and nothing done
      made.ended = true
      made.endedWith.push(bearer)
      for (const ws of first ?? open) await ws.close({ code: 4401 })
      if (made.revoke === 'slow') return // done, and busy telling its computers
      return route.fulfill({ status: 204, headers: CORS })
    }
    if (url.pathname === '/v1/me')
      return json({ daemon_name: name, token_name: again ? 'This browser-2' : 'This browser', version: 'test' })
    if (url.pathname === '/v1/devices')
      return json(
        ['This browser', ...made.devices].map((name, i) => ({ name, created_at: '2026-01-01T00:00:00Z', last_used_at: null, current: !i })),
      )
    if (url.pathname === '/v1/hub') return json({ url: null, name: null, connected: false })
    if (url.pathname === '/v1/sessions' || url.pathname === '/v1/nodes') return json([])
    return json({ detail: 'not here' }, 404)
  })
  await context.routeWebSocket(/box\.invalid/, (ws) => void open.add(ws))
  // What a page ever shows, each change of it: what flashes is caught too.
  await context.addInitScript(() => {
    const w = window as unknown as { shown: string[] }
    w.shown = []
    const look = () => void w.shown.push(document.body?.innerText ?? '')
    new MutationObserver(look).observe(document, { childList: true, subtree: true, characterData: true })
  })
  const pages: Page[] = []
  for (let i = 0; i < windows; i++) {
    const page = await context.newPage()
    if (!i) {
      await page.goto('/config.json') // the app's origin, before the app has read anything
      const entry = { id: 'box', name, url: 'https://box.invalid', token: 'made-up-token', streamAuth: 'subprotocol' }
      const list = JSON.stringify({ state: { daemons: [entry], pushPrompted: true }, version: 1 })
      await page.evaluate(([key, value]) => localStorage.setItem(key, value), [KEY, list] as const)
    }
    await page.goto('/settings/device')
    await expect(row(page, name)).toBeVisible({ timeout: COLD_LOAD_MS })
    await expect(page.getByText('Connected as This browser', { exact: true })).toBeVisible() // its stream is open
    pages.push(page)
  }
  return { made, pages }
}
const row = (page: Page, name = 'box') => page.getByRole('button', { name: `Forget ${name} on this device` })
const dialog = (page: Page) => page.getByRole('alertdialog')
const press = (page: Page, name: string | RegExp) => dialog(page).getByRole('button', { name }).click()
const REMOVED = /was removed|pair again|no longer accepts/i
const flashed = (page: Page) =>
  page.evaluate(
    (words) => (window as unknown as { shown: string[] }).shown.filter((text) => new RegExp(words, 'i').test(text)).length,
    REMOVED.source,
  )

for (const revoke of ['answers', 'slow'] as const)
  test(`the daemon ${revoke}: the row goes in both windows, and neither says it was removed`, async ({ context }) => {
    const { made, pages } = await setUp(context, { windows: 2 })
    made.revoke = revoke
    await row(pages[0]!).click()
    await press(pages[0]!, /^Forget/)
    for (const page of pages) await expect(row(page)).toHaveCount(0, { timeout: 7_000 }) // before an end with no answer is given up
    await pages[0]!.waitForTimeout(1_500) // what was on its way
    for (const page of pages) expect(await flashed(page)).toBe(0)
    expect(made.asked.filter((what) => what.startsWith('DELETE'))).toEqual(['DELETE /v1/devices/This%20browser'])
    expect(await pages[0]!.evaluate((key) => localStorage.getItem(key), KEY)).not.toContain('made-up-token')
  })

test('no answer, then Try again', async ({ context }) => {
  const { made, pages } = await setUp(context)
  const page = pages[0]!
  made.revoke = 'silent'
  await row(page).click()
  await press(page, /^Forget/)
  await expect(dialog(page)).toContainText('box did not answer', { timeout: 10_000 })
  await expect(dialog(page)).toContainText('revoke “This browser” from another paired device')
  made.revoke = 'answers'
  await press(page, /^Try again/)
  await expect(row(page)).toHaveCount(0)
  expect(await flashed(page)).toBe(0)
})

test('paired again: the device before is ended with its own token, and the new pairing is never shown as removed', async ({ context }) => {
  const { made, pages } = await setUp(context, { windows: 2 })
  const page = pages[0]!
  await page.getByRole('button', { name: 'Add a daemon' }).click()
  await page.getByRole('tab', { name: 'Code' }).click()
  await page.getByLabel('Daemon URL').fill('https://box.invalid')
  await page.getByLabel('Pairing code').fill('TEST-CODE')
  await page.getByRole('button', { name: 'Continue' }).click()
  await page.getByRole('button', { name: 'Pair', exact: true }).click()
  await expect(page.getByText('Paired', { exact: true })).toBeVisible()
  await expect.poll(() => made.endedWith).toEqual(['Bearer made-up-token'])
  await page.getByRole('button', { name: 'Continue' }).click()
  for (const each of pages) await expect(each.getByText('Connected as This browser-2', { exact: true })).toBeVisible()
  await page.waitForTimeout(1_500) // what was on its way
  for (const each of pages) expect(await flashed(each)).toBe(0)
  const list = (await page.evaluate((key) => localStorage.getItem(key), KEY))!
  expect(list).toContain('second-made-up-token')
  expect(list).not.toContain('"made-up-token"')
  expect(list).not.toContain('older') // known to have ended: nothing left to say
})

for (const [size, width, height] of [
  ['a phone', 412, 915],
  ['unfolded', 832, 838],
] as const)
  test.describe(size, () => {
    test.use({ viewport: { width, height }, hasTouch: true })

    test('three buttons and a long name fit', async ({ context }) => {
      const { made, pages } = await setUp(context, { name: LONG })
      const page = pages[0]!
      made.revoke = 'silent'
      await row(page, LONG).click()
      await press(page, /^Forget/)
      await expect(dialog(page)).toContainText('did not answer', { timeout: 10_000 })
      const box = (await dialog(page).boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(0)
      expect(box.x + box.width).toBeLessThanOrEqual(width)
      expect(await dialog(page).evaluate((d) => d.scrollWidth - d.clientWidth)).toBe(0)
      const tops = []
      for (const name of ['Cancel', 'Forget anyway', /^Try again/]) {
        const button = dialog(page).getByRole('button', { name })
        await expect(button).toBeInViewport({ ratio: 1 })
        tops.push((await button.boundingBox())!.y)
      }
      expect(new Set(tops).size).toBe(1) // side by side
      if (process.env.MUXTOWER_E2E_SHOTS) await page.screenshot({ path: `${process.env.MUXTOWER_E2E_SHOTS}/forget-silent-${width}.png` })
    })

    test('become the last device: the second press is not where the first one was', async ({ context }) => {
      const { made, pages } = await setUp(context)
      const page = pages[0]!
      await row(page).click()
      const first = (await dialog(page)
        .getByRole('button', { name: /^Forget/ })
        .boundingBox())!
      await expect.poll(() => made.asked.includes('GET /v1/devices')).toBe(true)
      made.devices = []
      const at = [first.x + first.width / 2, first.y + first.height / 2] as const
      await page.mouse.click(...at)
      const again = dialog(page).getByRole('button', { name: /^Forget all the same/ })
      await expect(again).toBeEnabled()
      await again.evaluate((b) => Promise.all(b.getAnimations().map((a) => a.finished))) // its colour changes over a moment
      const second = (await again.boundingBox())!
      expect(second.x + second.width).toBeLessThanOrEqual(first.x)
      if (process.env.MUXTOWER_E2E_SHOTS) await page.screenshot({ path: `${process.env.MUXTOWER_E2E_SHOTS}/forget-last-${width}.png` })
      await page.mouse.click(...at) // the second tap of a double one
      expect(made.ended).toBe(false)
    })
  })
