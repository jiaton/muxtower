// The bar of session tabs, on wide screens: a click opens a tab or goes to the one there is, reorder, close, a reload,
// the switch in Settings, its room by device, and its sizes for a finger.
import { expect, test, type Page } from '@playwright/test'
import { demoReady, openDemo, routeDrawn } from './demo'
import { messageBox } from './message-box'

const tabBar = (page: Page) => page.getByRole('navigation', { name: 'Open sessions' })
const tabIds = (page: Page) =>
  tabBar(page)
    .locator('[data-tab-id]')
    .evaluateAll((els) => els.map((el) => el.getAttribute('data-tab-id')))

test('desktop: a click opens a tab or goes to the one a session has; tabs are kept, reorder, close and switch off', async ({ browser }) => {
  const page = await openDemo(browser, '?keep#/d/demo/s/web-app', { viewport: { width: 1280, height: 800 } })
  await messageBox(page, { prompt: true })
  await expect(tabBar(page)).toHaveCount(0) // one session: no bar yet
  const row = (id: string) => page.locator(`[data-component="session list"] [data-row="demo/${id}"] [data-row-link]`).first()

  await row('shop-api').click()
  await expect.poll(() => tabIds(page)).toEqual(['demo/web-app', 'demo/shop-api'])
  await row('docs').click()
  await row('plan-launch').click()
  const four = ['demo/web-app', 'demo/shop-api', 'demo/docs', 'demo/plan-launch']
  await expect.poll(() => tabIds(page)).toEqual(four)
  await row('shop-api').click()
  await expect(tabBar(page).locator('[data-tab-active]')).toHaveAttribute('data-tab-id', 'demo/shop-api')
  expect(await tabIds(page)).toEqual(four)

  await page.reload()
  await demoReady(page)
  await expect.poll(() => tabIds(page)).toEqual(four)

  // Dragged onto the tab before it.
  const at = async (id: string) => (await tabBar(page).locator(`[data-tab-id="${id}"]`).boundingBox())!
  const from = await at('demo/shop-api')
  const to = await at('demo/web-app')
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(from.x + from.width / 2 - 12, from.y + from.height / 2, { steps: 3 })
  await page.mouse.move(to.x + to.width / 4, to.y + to.height / 2, { steps: 10 })
  await page.mouse.up()
  await expect.poll(() => tabIds(page)).toEqual(['demo/shop-api', 'demo/web-app', 'demo/docs', 'demo/plan-launch'])
  await expect(page.locator('.cursor-grabbing')).toHaveCount(0)

  // Closed: the tab that slides into its place opens. With one left there is no bar.
  const close = () =>
    tabBar(page)
      .locator('[data-tab-active]')
      .getByRole('button', { name: /^Close / })
      .click()
  for (const next of ['web-app', 'docs', 'plan-launch']) {
    await close()
    await expect(page).toHaveURL(new RegExp(`/s/${next}`))
  }
  await expect(tabBar(page)).toHaveCount(0)

  await row('shop-api').click()
  await expect(tabBar(page)).toBeVisible()
  await page.getByRole('link', { name: /^Settings/ }).click()
  await page.getByRole('link', { name: /^Sessions/ }).click()
  const toggle = page.getByRole('switch', { name: 'Open sessions in tabs' })
  await routeDrawn(toggle)
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await page.getByRole('link', { name: /^All/ }).click()
  await row('docs').click()
  await expect(page.getByPlaceholder('Message the agent')).toBeVisible()
  await expect(tabBar(page)).toHaveCount(0)
  await page.context().close()
})

for (const [name, click] of [
  ['Ctrl/Cmd+click', { modifiers: ['ControlOrMeta'] }],
  ['a middle click', { button: 'middle' }],
] as const)
  test(`${name} on a row is the browser’s own, and the row’s menu has no "Open in new tab"`, async ({ browser }) => {
    const page = await openDemo(browser, '#/d/demo/s/docs', { viewport: { width: 1280, height: 800 } })
    const row = page.locator('[data-component="session list"] [data-row="demo/shop-api"] [data-row-link]').first()
    await routeDrawn(row)
    // Asked of the click itself, not of the page it opens: the headless browser now and then opens none (a click left alone
    // on a link, seen on the app without tabs too).
    await page.evaluate(() => {
      for (const type of ['click', 'auxclick'])
        addEventListener(type, (e) => {
          const link = (e.target as Element).closest('a')
          document.documentElement.dataset.clicked = `${link?.getAttribute('href')} ${e.defaultPrevented ? 'taken' : 'left alone'}`
        })
    })
    await row.click(click as Parameters<typeof row.click>[0])
    await expect(page.locator('html')).toHaveAttribute('data-clicked', /\/s\/shop-api.* left alone$/)
    await page.bringToFront()
    await expect(page).toHaveURL(/\/s\/docs/)
    await expect(tabBar(page)).toHaveCount(0)
    await row.click({ button: 'right' })
    await expect(page.getByRole('menuitem', { name: /Pin/ })).toBeVisible()
    await expect(page.getByRole('menuitem', { name: 'Open in new tab' })).toHaveCount(0)
    await page.context().close()
  })

// Two tabs kept from a wide window, so that only the room for them decides.
const TWO_TABS = JSON.stringify({
  state: { enabled: true, tabs: ['web-app', 'shop-api'].map((sessionId) => ({ daemonId: 'demo', sessionId })), activeKey: 'demo/web-app' },
  version: 1,
})
for (const [name, viewport, shown] of [
  ['a phone upright', { width: 390, height: 844 }, 0],
  ['a phone sideways', { width: 932, height: 430 }, 0],
  ['a tablet upright', { width: 820, height: 1180 }, 0],
  ['a tablet sideways', { width: 1180, height: 820 }, 1],
] as const) {
  test(`${name}: ${shown ? 'the tab bar' : 'no tab bar'}`, async ({ browser }) => {
    const context = await browser.newContext({ viewport, hasTouch: true, isMobile: true })
    const page = await context.newPage()
    await page.addInitScript((kept) => localStorage.setItem('muxtower-demo:muxtower.session-tabs', kept), TWO_TABS)
    await openDemo(page, '?keep#/d/demo/s/web-app')
    await messageBox(page, { prompt: true })
    await expect(tabBar(page)).toHaveCount(shown)
    await context.close()
  })
}

test('the tabs of a machine this browser no longer has are gone from its storage, names too', async ({ page }) => {
  const kept = JSON.parse(TWO_TABS)
  kept.state.tabs.push({ key: 'removed/s1', daemonId: 'removed', sessionId: 's1', name: 'Quarterly plan' })
  await page.addInitScript((tabs) => localStorage.setItem('muxtower-demo:muxtower.session-tabs', tabs), JSON.stringify(kept))
  await openDemo(page, '?keep#/')
  const stored = () => page.evaluate(() => localStorage.getItem('muxtower.session-tabs') ?? '')
  await expect.poll(stored).not.toContain('Quarterly plan')
  expect(await stored()).toContain('shop-api')
})

test('two windows of one browser show the same tabs, on and off; what is open stays each one’s own', async ({ browser }) => {
  const one = await openDemo(browser, '?keep#/d/demo/s/docs', { viewport: { width: 1280, height: 800 } })
  const row = (id: string) => one.locator(`[data-component="session list"] [data-row="demo/${id}"] [data-row-link]`).first()
  await routeDrawn(row('shop-api'))
  await row('shop-api').click()
  await expect.poll(() => tabIds(one)).toEqual(['demo/docs', 'demo/shop-api'])
  const two = await openDemo(await one.context().newPage(), '?keep#/d/demo/s/docs')
  const marked = (page: Page) => tabBar(page).locator('[data-tab-active]')
  await expect.poll(() => tabIds(two)).toEqual(['demo/docs', 'demo/shop-api'])

  // Opened in one: there in the other, whose page and marked tab stay.
  await row('plan-launch').click()
  await expect.poll(() => tabIds(two)).toEqual(['demo/docs', 'demo/shop-api', 'demo/plan-launch'])
  await expect(marked(two)).toHaveAttribute('data-tab-id', 'demo/docs')
  await expect(two).toHaveURL(/\/s\/docs/)

  // Closed in the other, the one open here: gone from both, this page stays.
  await tabBar(two).locator('[data-tab-id="demo/plan-launch"]').click({ button: 'middle' })
  await expect.poll(() => tabIds(one)).toEqual(['demo/docs', 'demo/shop-api'])
  await expect(marked(one)).toHaveCount(0)
  await expect(one).toHaveURL(/\/s\/plan-launch/)

  // Switched off in one: off in the other.
  await two.getByRole('link', { name: /^Settings/ }).click()
  await two.getByRole('link', { name: /^Sessions/ }).click()
  const toggle = two.getByRole('switch', { name: 'Open sessions in tabs' })
  await routeDrawn(toggle)
  await toggle.click()
  await expect(tabBar(one)).toHaveCount(0)
  await expect(one).toHaveURL(/\/s\/plan-launch/)
  await one.context().close()
})

test('a computer removed from its hub takes its tabs and names with it, the tabs switched off too', async ({ page }) => {
  const kept = JSON.parse(TWO_TABS)
  kept.state.enabled = false
  kept.state.tabs.push(
    { daemonId: 'demo', sessionId: 'attic~s1', name: 'Quarterly plan' },
    { daemonId: 'demo', sessionId: 'laptop~s1', name: 'On the laptop' },
  )
  await page.addInitScript((tabs) => localStorage.setItem('muxtower-demo:muxtower.session-tabs', tabs), JSON.stringify(kept))
  await openDemo(page, '?keep#/d/demo/s/docs')
  const stored = () => page.evaluate(() => localStorage.getItem('muxtower.session-tabs') ?? '')
  await expect.poll(stored).not.toContain('Quarterly plan')
  expect(await stored()).toContain('On the laptop')
})

test('desktop: many tabs scroll sideways, the open one wide enough to read and in view', async ({ browser }) => {
  const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport: { width: 1280, height: 800 } })
  await messageBox(page, { prompt: true })
  const rows = page.locator('[data-component="session list"] [data-row-link]')
  for (let i = 0; i < 8; i++) await rows.nth(i).click()
  await expect.poll(async () => (await tabIds(page)).length).toBeGreaterThanOrEqual(8)

  const measured = () =>
    tabBar(page).evaluate((nav) => {
      const bar = nav.querySelector('[data-scroll-row]')!.getBoundingClientRect()
      const widths = [...nav.querySelectorAll('[data-tab-id]:not([data-tab-active])')].map((el) => el.getBoundingClientRect().width)
      const open = nav.querySelector('[data-tab-active]')!.getBoundingClientRect()
      return { narrowest: Math.min(...widths), open: open.width, inView: open.left >= bar.left - 1 && open.right <= bar.right + 1 }
    })
  await expect.poll(async () => (await measured()).inView).toBe(true)
  expect((await measured()).narrowest).toBeGreaterThanOrEqual(96)
  expect((await measured()).open).toBeGreaterThanOrEqual(224)

  // The first tab, scrolled out of view, opens and comes into view.
  const firstId = (await tabIds(page))[0]!
  await tabBar(page).locator(`[data-tab-id="${firstId}"] a`).click()
  await expect(tabBar(page).locator(`[data-tab-id="${firstId}"]`)).toHaveAttribute('data-tab-active', 'true')
  await expect.poll(async () => (await measured()).inView).toBe(true)
  await page.context().close()
})

test('a finger: each tab is 40 px high, the open one has a 40 px × of its own, and a tap on it closes the tab', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1180, height: 820 }, hasTouch: true, isMobile: true })
  const page = await context.newPage()
  await page.addInitScript((kept) => localStorage.setItem('muxtower-demo:muxtower.session-tabs', kept), TWO_TABS)
  await openDemo(page, '?keep#/d/demo/s/web-app')
  const links = tabBar(page).getByRole('link')
  await expect(links).toHaveCount(2)
  for (const link of await links.all()) expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(40)
  const close = tabBar(page).getByRole('button', { name: /^Close / })
  await expect(close.filter({ visible: true })).toHaveCount(1)
  const box = (await close.filter({ visible: true }).boundingBox())!
  expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(40)
  // Its name ends before the ×.
  const name = (await tabBar(page).locator('[data-tab-active] a span').last().boundingBox())!
  expect(name.x + name.width).toBeLessThanOrEqual(box.x + 1)
  await close.filter({ visible: true }).tap()
  await expect(tabBar(page)).toHaveCount(0) // one tab left: no bar
  await expect(page).toHaveURL(/\/s\/shop-api/)
  await context.close()
})
