// Multi-tab session bar on desktop/tablet: replace on click, open in new tab via Ctrl/Meta+click,
// middle-click or row menu, drag-to-reorder, persistence across reloads, browser setting toggle, and hidden on phones.
import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'
import { messageBox } from './message-box'

const tabBar = (page: Page) => page.getByRole('navigation', { name: 'Open sessions' })
const tabIds = (page: Page) =>
  tabBar(page)
    .locator('[data-tab-id]')
    .evaluateAll((els) => els.map((el) => el.getAttribute('data-tab-id')))

test('desktop: single click replaces active tab; Ctrl+click, middle-click and menu open new tabs; persists, reorders, closes and toggles off', async ({
  browser,
}) => {
  const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport: { width: 1280, height: 800 } })
  await messageBox(page, { prompt: true })
  // Only one session is open: tab bar stays hidden until 2+ tabs exist.
  await expect(tabBar(page)).toHaveCount(0)

  const rows = page.locator('[data-component="session list"] [data-row-link]')
  const second = rows.nth(1)
  const third = rows.nth(2)
  const fourth = rows.nth(3)
  await expect(fourth).toBeVisible()

  // Single click replaces the active tab in place (still only 1 tab, so tab bar remains hidden).
  await second.click()
  await expect(tabBar(page)).toHaveCount(0)

  // Switching to another folder/project in the sidebar and clicking a session still replaces the current tab (no extra tab opened).
  await page
    .getByRole('navigation', { name: 'Sessions' })
    .getByRole('link', { name: /^acme\/shop-api/ })
    .first()
    .click()
  await page.locator('[data-component="session list"] [data-row-link]').first().click()
  await expect(tabBar(page)).toHaveCount(0)
  await page
    .getByRole('navigation', { name: 'Sessions' })
    .getByRole('link', { name: /^All sessions/ })
    .click()
  await expect(fourth).toBeVisible()
  await second.click()
  await expect(tabBar(page)).toHaveCount(0)

  // Pin the single open tab in one click from the session header: the tab bar appears and the next single-click opens a new tab instead of replacing it.
  await page.getByRole('button', { name: 'Pin tab', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Unpin tab', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(tabBar(page)).toBeVisible()
  await expect.poll(() => tabIds(page)).toHaveLength(1)
  const [firstId] = await tabIds(page)

  // Single-clicking another session now opens it as a second tab alongside the pinned tab.
  await third.click()
  await expect.poll(() => tabIds(page)).toHaveLength(2)

  // Unpin the first tab directly from its pin button in the tab bar.
  const firstTabEl = tabBar(page).locator('[data-tab-id]').first()
  await firstTabEl.getByRole('button', { name: /^Unpin tab / }).click()
  await expect(firstTabEl.getByRole('button', { name: /^Pin tab / })).toHaveAttribute('aria-pressed', 'false')

  // Middle-click opens a third tab alongside them.
  await fourth.click({ button: 'middle' })
  await expect.poll(() => tabIds(page)).toHaveLength(3)

  // Row menu "Open in new tab" opens another tab (or focuses existing).
  await rows.first().click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Open in new tab' }).click()
  const beforeReload = await tabIds(page)
  expect(beforeReload.length).toBeGreaterThanOrEqual(3)
  expect(beforeReload).toContain(firstId)

  // Persisted to localStorage in order (note: the demo entry intentionally clears storage on page reload).
  const persisted = await page.evaluate(() => JSON.parse(localStorage.getItem('muxtower.session-tabs') ?? '{}'))
  expect(persisted.state?.enabled).toBe(true)
  expect(persisted.state?.tabs?.map((t: { key: string }) => t.key)).toEqual(beforeReload)

  // Drag the last (active, fully visible) tab left onto the previous tab to reorder.
  const count = beforeReload.length
  const dragTab = tabBar(page)
    .locator('[data-tab-id]')
    .nth(count - 1)
  const targetTab = tabBar(page)
    .locator('[data-tab-id]')
    .nth(count - 2)
  const aBox = (await dragTab.boundingBox())!
  const bBox = (await targetTab.boundingBox())!
  await page.mouse.move(aBox.x + aBox.width / 2, aBox.y + aBox.height / 2)
  await page.mouse.down()
  await page.mouse.move(aBox.x + aBox.width / 2 - 12, aBox.y + aBox.height / 2, { steps: 3 })
  await page.mouse.move(bBox.x + bBox.width / 4, bBox.y + bBox.height / 2, { steps: 10 })
  await page.mouse.up()
  await expect.poll(async () => (await tabIds(page))[count - 2]).toBe(beforeReload[count - 1])
  await expect(page.locator('.cursor-grabbing')).toHaveCount(0)

  // Close tabs down to 1: the tab bar hides once only a single tab remains.
  const countBeforeClose = (await tabIds(page)).length
  await tabBar(page)
    .locator('[data-tab-active="true"]')
    .getByRole('button', { name: /^Close / })
    .click()
  await expect.poll(async () => (await tabIds(page)).length).toBe(countBeforeClose - 1)
  while ((await tabBar(page).count()) > 0 && (await tabIds(page)).length > 1) {
    await tabBar(page)
      .locator('[data-tab-active="true"]')
      .getByRole('button', { name: /^Close / })
      .click()
    await expect.poll(async () => ((await tabBar(page).count()) ? (await tabIds(page)).length : 1)).toBeLessThan(countBeforeClose)
    if ((await tabBar(page).count()) === 0) break
  }
  await expect(tabBar(page)).toHaveCount(0)

  // Open a second tab again, then disable in Settings › Sessions › Open sessions in tabs.
  await third.click({ modifiers: ['Control'] })
  await expect(tabBar(page)).toBeVisible()
  await page.getByRole('link', { name: /^Settings/ }).click()
  await page.getByRole('link', { name: /^Sessions/ }).click()
  const toggle = page.getByRole('switch', { name: 'Open sessions in tabs' })
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')

  await page.getByRole('link', { name: /^All/ }).click()
  await page.locator('[data-component="session list"] [data-row-link]').first().click()
  await expect(page.locator('section:has(textarea) header h1')).toBeVisible()
  await expect(tabBar(page)).toHaveCount(0)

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

test('desktop: many tabs scroll sideways, the open one wide enough to read and in view', async ({ browser }) => {
  const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport: { width: 1280, height: 800 } })
  await messageBox(page, { prompt: true })
  const rows = page.locator('[data-component="session list"] [data-row-link]')
  for (let i = 0; i < 8; i++) await rows.nth(i).click({ modifiers: ['Control'] })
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
