// A swipe right inside a session brings the list's drawer, whichever way the page came to be narrow: the sidebar's drawer and
// the list's hand their pull to the same place, and the page is drawn in steps as the width changes (a media query tells
// each part of the app by itself), which a test's DOM does not do.
import { expect, type Browser, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'

type Size = readonly [width: number, height: number]
const UNFOLDED: Size = [832, 838]
const SESSION = '#/d/demo/s/docs-site'

const open = (browser: Browser, path: string, [width, height]: Size) =>
  openDemo(browser, path, { viewport: { width, height }, hasTouch: true, isMobile: true })
const turn = (page: Page, [width, height]: Size) => page.setViewportSize({ width, height })
// By their mark, not their role: a shut one is there, but inert.
const list = (page: Page) => page.locator('[data-drawer][aria-label="Sessions"]')
const sidebar = (page: Page) => page.locator('[data-drawer][aria-label="Navigation"]')

/** Its conversation, whose rows stay as they are when the page folds: a terminal draws its lines anew at the new width, and a
 *  finger on one of them then is no longer heard of. */
async function conversation(page: Page) {
  await page.getByRole('radio', { name: 'Conversation' }).click()
  await routeDrawn(page.getByRole('log', { name: 'Conversation' }))
}

/** A finger right across the middle of the page, through the browser's own touch input. */
async function swipeRight(page: Page) {
  const { width, height } = page.viewportSize()!
  const cdp = await page.context().newCDPSession(page)
  const at = (x: number) => [{ x, y: Math.round(height * 0.4) }]
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(width * 0.25) })
  for (let i = 1; i <= 12; i++) {
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: at(width * (0.25 + (0.6 * i) / 12)) })
    await page.waitForTimeout(16)
  }
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await cdp.detach()
}

for (const folded of [
  [360, 800],
  [412, 915],
] as const) {
  test(`folded to ${folded[0]} with a session open, a swipe right brings the list, and one on the list the sidebar`, async ({
    browser,
  }) => {
    const page = await open(browser, SESSION, UNFOLDED)
    await conversation(page)
    await turn(page, folded)
    await expect(list(page)).toBeAttached()
    await swipeRight(page)
    await expect(list(page)).toHaveAttribute('aria-modal', 'true')
    await swipeRight(page)
    await expect(sidebar(page)).toHaveAttribute('aria-modal', 'true')
  })

  test(`unfolded from ${folded[0]} and folded again, a swipe right brings the list`, async ({ browser }) => {
    const page = await open(browser, SESSION, folded)
    await conversation(page)
    await turn(page, UNFOLDED)
    await expect(list(page)).toHaveCount(0)
    await turn(page, folded)
    await expect(list(page)).toBeAttached()
    await swipeRight(page)
    await expect(list(page)).toHaveAttribute('aria-modal', 'true')
  })
}
