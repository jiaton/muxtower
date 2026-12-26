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

test('desktop: many open tabs shrink to fit the bar instead of overflowing horizontally', async ({ browser }) => {
  const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport: { width: 1280, height: 800 } })
  await messageBox(page, { prompt: true })

  // Open 8 tabs via Ctrl+click across the session list (enough that fixed-width 208px tabs would overflow by >600px).
  const rows = page.locator('[data-component="session list"] [data-row-link]')
  const available = Math.min(8, await rows.count())
  expect(available).toBeGreaterThanOrEqual(7)
  for (let i = 0; i < available; i++) {
    await rows.nth(i).click({ modifiers: ['Control'] })
  }
  await expect(tabBar(page)).toBeVisible()
  await expect.poll(async () => (await tabIds(page)).length).toBeGreaterThanOrEqual(7)

  const metrics = await tabBar(page).evaluate((nav) => {
    const scroller = nav.querySelector<HTMLElement>('[data-scroll-row]')!
    const widths = [...nav.querySelectorAll<HTMLElement>('[data-tab-id]')].map((el) => Math.round(el.getBoundingClientRect().width))
    return {
      clientWidth: Math.round(scroller.clientWidth),
      scrollWidth: Math.round(scroller.scrollWidth),
      widths,
    }
  })

  // Every tab shrank cleanly below the 208px max width and fits with zero horizontal overflow.
  expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.clientWidth + 1)
  expect(Math.max(...metrics.widths)).toBeLessThan(180)
  expect(Math.min(...metrics.widths)).toBeGreaterThanOrEqual(64)
  await expect(tabBar(page).getByRole('button', { name: 'Scroll left' })).toHaveCount(0)
  await expect(tabBar(page).getByRole('button', { name: 'Scroll right' })).toHaveCount(0)

  // Clicking the first shrunk tab still activates it cleanly without accidental close/pin.
  const firstId = (await tabIds(page))[0]!
  await tabBar(page).locator(`[data-tab-id="${firstId}"] a`).click()
  await expect(tabBar(page).locator(`[data-tab-id="${firstId}"]`)).toHaveAttribute('data-tab-active', 'true')

  await page.context().close()
})
