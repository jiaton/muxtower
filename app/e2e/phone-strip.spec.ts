// The pinned sessions on a phone, a foldable folded, a window as narrow: one strip of tabs at the top of the list, on its page
// and in its drawer over an open session, whose own page has none.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

const PHONE = { viewport: { width: 412, height: 915 }, screen: { width: 412, height: 915 }, hasTouch: true, isMobile: true }
const EIGHT = ['web-app', 'laptop~infra', 'lead', 'pm', 'bill-lead', 'laptop~mobile-push', 'docs', 'nightly-train']

const list = (page: Page) => page.locator('[data-component="session list"]')
const strip = (page: Page) => page.getByRole('navigation', { name: 'Pinned sessions' })
const tab = (page: Page, id: string) => strip(page).locator(`[data-tab-id="demo/${id}"]`)
const tabIds = (page: Page) =>
  strip(page)
    .locator('[data-tab-id]')
    .evaluateAll((all) => all.map((el) => (el as HTMLElement).dataset.tabId!.replace('demo/', '')))
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"] [data-row-link]`).first()
const chosen = (page: Page) => list(page).locator('nav[aria-label="Projects"] a[data-current="true"]')
const heading = (page: Page) => page.locator('[data-component="session header"] h1')
const drawer = (page: Page) => page.getByRole('dialog', { name: 'Sessions' })
const back = (page: Page) => list(page).getByRole('button', { name: /^Back to/ })
/** What scrolls in the strip. */
const scroller = (page: Page) => strip(page).locator('[data-scroll-row]')
const shownAt = (page: Page) => page.evaluate(() => location.hash)

async function open(browser: Browser, path: string, pins = 8) {
  const page = await (await browser.newContext(PHONE)).newPage()
  await page.addInitScript(
    (all) => {
      const key = 'muxtower-demo:muxtower.demo-pins'
      if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(Object.fromEntries(all.map((id) => [id, true]))))
    },
    EIGHT.slice(0, pins),
  )
  await openDemo(page, `?keep#${path}`)
  await expect(page.locator('[data-tab-id]')).toHaveCount(pins)
  return page
}
/** The list's drawer over the open session. */
async function openDrawer(page: Page) {
  await page
    .getByRole('button', { name: /^Show sessions/ })
    .first()
    .tap()
  await expect(drawer(page)).toBeVisible()
  await expect(drawer(page)).toHaveCSS('translate', 'none') // done sliding
  await expect(strip(page)).toBeInViewport()
}

for (const pins of [3, 8])
  test(`${pins} pinned: one line at the top of the list, no Pinned group, each in its own project`, async ({ browser }) => {
    const page = await open(browser, '/', pins)
    const bar = (await strip(page).boundingBox())!
    const inside = await list(page).evaluate((el) => el.clientWidth) // the screen, less the line at the list's right edge
    expect(inside).toBeGreaterThanOrEqual(411)
    expect([bar.x, bar.y, bar.width].map(Math.round)).toEqual([0, 0, inside])
    expect(bar.height).toBeLessThan(40)
    await expect(list(page).locator('section[aria-label="Pinned"]')).toHaveCount(0)
    await expect(row(page, 'web-app')).toHaveCount(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
    const goesOn = await scroller(page).evaluate((el) => el.scrollWidth > el.clientWidth)
    expect(goesOn).toBe(pins === 8)
    await page.context().close()
  })

test('a cutout: its room is taken once over the strip, on the list’s page and in its drawer', async ({ browser }) => {
  for (const path of ['/', '/d/demo/s/web-app']) {
    const page = await open(browser, path)
    if (path !== '/') await openDrawer(page)
    const at = async () => {
      const [bar, title] = [await strip(page).boundingBox(), await list(page).getByRole('heading', { level: 1 }).boundingBox()]
      return [bar!.y, title!.y].map(Math.round)
    }
    const [bar, title] = await at()
    expect(bar).toBe(0)
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Emulation.setSafeAreaInsetsOverride', { insets: { top: 40, topMax: 40, left: 0, right: 0, bottom: 0 } } as never)
    await expect.poll(at).toEqual([40, title! + 40])
    await page.context().close()
  }
})

test('a tab opens its session, in its group; Back is the list as it was; the session’s own page has no strip', async ({ browser }) => {
  const page = await open(browser, '/?chip=product')
  await page.setViewportSize({ width: 412, height: 600 }) // more rows than fit
  await routeDrawn(row(page, 'web-app'))
  await list(page).locator('[data-row]').last().scrollIntoViewIfNeeded()
  const box = list(page).locator('.overflow-y-auto').first()
  const place = await box.evaluate((el) => Math.round(el.scrollTop))
  expect(place).toBeGreaterThan(0)
  await tab(page, 'laptop~infra').tap()
  await routeDrawn(heading(page))
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await expect(strip(page)).toBeHidden()
  await page.goBack()
  await expect(chosen(page)).toHaveText(/^Product/)
  expect(await shownAt(page)).toBe('#/?chip=product')
  await expect.poll(() => box.evaluate((el) => Math.round(el.scrollTop))).toBe(place)
  await page.goForward()
  await expect(heading(page)).toHaveText('infra')
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await page.reload()
  await routeDrawn(heading(page))
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await page.context().close()
})

for (const [what, search] of [
  ['a search', 'chip=product&q=web'],
  ['another grouping', 'group=status'],
] as const)
  test(`a list with ${what} stays as it is`, async ({ browser }) => {
    const page = await open(browser, `/?${search}`)
    await tab(page, 'laptop~infra').tap()
    await routeDrawn(heading(page))
    expect(await shownAt(page)).toBe(`#/d/demo/s/laptop~infra?${search}`)
    await page.goBack()
    expect(await shownAt(page)).toBe(`#/?${search}`)
    await expect(back(page)).toHaveCount(0)
    await page.context().close()
  })

test('a row, of a pinned session too, leaves the group as it is', async ({ browser }) => {
  const page = await open(browser, '/')
  for (const id of ['web-app', 'shop-api']) {
    await row(page, id).tap()
    await expect(heading(page)).toHaveText(id)
    expect(await shownAt(page)).toBe(`#/d/demo/s/${id}`)
    await page.goBack()
    await expect(row(page, id)).toBeVisible()
  }
  await page.context().close()
})

test('in the drawer a tab opens its session in place of the one shown, in its group, and closes the drawer', async ({ browser }) => {
  const page = await open(browser, '/?chip=product')
  await tab(page, 'web-app').tap()
  await expect(heading(page)).toHaveText('web-app')
  await openDrawer(page)
  await expect(tab(page, 'web-app')).toHaveAttribute('data-tab-active', 'true')
  await tab(page, 'laptop~infra').tap()
  await expect(heading(page)).toHaveText('infra')
  await expect(drawer(page)).toBeHidden()
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await page.goBack() // as after a row there: it took the drawer's place in the history, not the session's under it
  await expect(heading(page)).toHaveText('web-app')
  expect(await shownAt(page)).toBe('#/d/demo/s/web-app?chip=product')
  await expect(drawer(page)).toBeHidden()
  await page.goBack()
  await expect(chosen(page)).toHaveText(/^Product/)
  expect(await shownAt(page)).toBe('#/?chip=product')
  await page.context().close()
})

test('two tabs in the drawer one after the other: Back goes through the sessions as they were opened, no drawer between', async ({
  browser,
}) => {
  const page = await open(browser, '/')
  await tab(page, 'web-app').tap()
  for (const [id, name] of [
    ['laptop~infra', 'infra'],
    ['docs', 'docs'],
  ] as const) {
    await openDrawer(page)
    await tab(page, id).tap()
    await expect(heading(page)).toHaveText(name)
    await expect(drawer(page)).toBeHidden()
  }
  for (const name of ['infra', 'web-app']) {
    await page.goBack()
    await expect(heading(page)).toHaveText(name)
    await expect(drawer(page)).toBeHidden()
  }
  await page.goBack()
  await expect(page).toHaveURL(/#\/$/)
  await page.context().close()
})

test('the open session’s own tab: its group, if that is another; and the drawer closes', async ({ browser }) => {
  const page = await open(browser, '/d/demo/s/laptop~infra?chip=product')
  await routeDrawn(heading(page))
  for (let i = 0; i < 2; i++) {
    await openDrawer(page)
    await tab(page, 'laptop~infra').tap()
    await expect(drawer(page)).toBeHidden()
    expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  }
  await page.context().close()
})

test('chosen folded, opened out before the list has come to it: the list is at its row, and stays', async ({ browser }) => {
  const page = await open(browser, '/?chip=product')
  await tab(page, 'laptop~infra').tap()
  await page.setViewportSize({ width: 832, height: 838 })
  await expect(row(page, 'laptop~infra')).toBeInViewport()
  await expect(chosen(page)).toHaveText(/^Ops/)
  const box = list(page).locator('.overflow-y-auto').first()
  const place = await box.evaluate((el) => el.scrollTop)
  await page.waitForTimeout(700)
  expect(await box.evaluate((el) => el.scrollTop)).toBe(place)
  await page.context().close()
})

/** A finger drawn sideways by `dx`, through the browser's own touch input. */
async function draw(page: Page, from: { x: number; y: number }, dx: number) {
  const cdp = await page.context().newCDPSession(page)
  const at = (x: number) => [{ x, y: from.y }]
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(from.x) })
  for (let i = 1; i <= 12; i++) {
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: at(from.x + (dx * i) / 12) })
    await page.waitForTimeout(12)
  }
  await page.waitForTimeout(150) // held: no fling
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await cdp.detach()
  await page.waitForTimeout(400) // what it might have set off
}

for (const where of ['the list’s page', 'the drawer'] as const)
  test(`eight tabs, ${where}: a finger along the strip scrolls the strip and nothing else, at its two ends too`, async ({ browser }) => {
    test.setTimeout(60_000)
    const inDrawer = where === 'the drawer'
    const page = await open(browser, inDrawer ? '/d/demo/s/web-app' : '/')
    if (inDrawer) await openDrawer(page)
    const place = () => scroller(page).evaluate((el) => Math.round(el.scrollLeft))
    const most = await scroller(page).evaluate((el) => el.scrollWidth - el.clientWidth)
    expect(most).toBeGreaterThan(200)
    const url = page.url()
    const box = (await strip(page).boundingBox())!
    const from = { x: box.x + box.width / 2, y: box.y + box.height / 2 }
    // Where the strip starts, which way the finger goes, and which way that moves the strip (0: it is at that end).
    for (const [start, dx, moves] of [
      [0, 120, 0],
      [0, -120, 1],
      [100, 120, -1],
      [100, -120, 1],
      [most, 120, -1],
      [most, -120, 0],
    ] as const) {
      await scroller(page).evaluate((el, x) => (el.scrollLeft = x), start)
      const was = await place()
      await draw(page, from, dx)
      const what = `from ${start}, ${dx} px`
      expect(Math.sign((await place()) - was), what).toBe(moves)
      if (inDrawer) await expect(drawer(page), what).toBeVisible()
      await expect(page.getByRole('dialog', { name: 'Navigation' }), what).toHaveCount(0)
      expect(page.url(), what).toBe(url)
      expect((await strip(page).boundingBox())!.x, what).toBe(box.x)
    }
    // Begun on the list below it, the same two go on as before: left closes the drawer, right brings the sidebar.
    const below = { x: 300, y: (await list(page).getByRole('heading', { level: 1 }).boundingBox())!.y + 10 }
    if (inDrawer) {
      await draw(page, below, -280)
      await expect(drawer(page)).toBeHidden()
    } else {
      await draw(page, { ...below, x: 60 }, 300)
      await expect(page.locator('[data-drawer][aria-modal="true"]')).toHaveCount(1)
    }
    await page.context().close()
  })

test('in the drawer a tab held, moved and let go off the strip: the order as it was, no session opened, the drawer still open', async ({
  browser,
}) => {
  const page = await open(browser, '/d/demo/s/web-app')
  await openDrawer(page)
  const before = await tabIds(page)
  const url = page.url()
  const cdp = await page.context().newCDPSession(page)
  const at = (await tab(page, before[1]!).boundingBox())!
  const [x, y] = [at.x + at.width / 2, at.y + at.height / 2]
  const send = (type: 'touchStart' | 'touchMove' | 'touchEnd', points: { x: number; y: number }[]) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points })
  for (const [down, order] of [
    [200, 'as it was'],
    [0, 'moved'],
  ] as const) {
    await send('touchStart', [{ x, y }])
    await page.waitForTimeout(400)
    for (let i = 1; i <= 10; i++) {
      await send('touchMove', [{ x: x - 11 * i, y: y + (down * i) / 10 }])
      await page.waitForTimeout(16)
    }
    await send('touchEnd', [])
    await page.waitForTimeout(500)
    const now = await tabIds(page)
    if (order === 'as it was') expect(now).toEqual(before)
    else expect(now.slice(0, 2)).toEqual([before[1], before[0]])
    await expect(drawer(page)).toBeVisible()
    expect(page.url()).toBe(url)
  }
  await page.context().close()
})
