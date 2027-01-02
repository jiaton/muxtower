import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

// The Concierge restarted from its own menu, whole: asked, the one before archived, and the page or the list going on with
// the new one. The rules are vitest's (restart-concierge.test.tsx, use-follow-restart.test.tsx); here, a real browser's
// history with the app's own router and its overlays' entries in it.

const LIST = /#\/(\?.*)?$/
const OLD = /\/s\/concierge$/
const NEW = /\/s\/concierge-2$/
const row = (page: Page) => page.getByRole('link', { name: /Concierge/ }).first()
const needsMe = (page: Page) => page.getByRole('menuitemradio', { name: /^Only when it needs me/ })

async function openList(page: Page) {
  await openDemo(page, '?concierge#/')
  await expect(row(page)).toHaveAttribute('href', OLD)
}

async function openPage(page: Page) {
  await row(page).click()
  await expect(page).toHaveURL(OLD)
  await routeDrawn(page.getByRole('button', { name: 'More actions' }))
}

const pageMenu = (page: Page) => page.getByRole('button', { name: 'More actions' }).click()

/** The press that opens its row's menu: a right click; from a finger a long press comes as the same event. */
const rowMenu = (page: Page) => row(page).click({ button: 'right' })

async function setLevel(page: Page) {
  await needsMe(page).click()
  await expect(page.getByRole('menu')).toHaveCount(0)
}

async function restart(page: Page) {
  await page.getByRole('menuitem', { name: /^Restart…/ }).click()
  const ask = page.getByRole('alertdialog', { name: 'Restart the Concierge?' })
  await expect(ask.getByRole('button', { name: 'Cancel' })).toBeFocused()
  await ask.getByRole('button', { name: 'Restart' }).click()
  await expect(ask).toHaveCount(0)
}

/** Until no closed overlay's history entry is on top: each is taken back a moment after it closes, and a Back pressed
 *  before that takes that entry alone. */
const entriesGone = (page: Page) =>
  expect.poll(() => page.evaluate(() => (history.state as Record<string, unknown> | null)?.muxtowerLayer ?? 0)).toBe(0)

/** What the owner had set is set on the new one. */
async function levelKept(page: Page, menu: (page: Page) => Promise<void>) {
  await menu(page)
  await expect(needsMe(page)).toHaveAttribute('aria-checked', 'true')
  await page.keyboard.press('Escape')
  await expect(page.getByRole('menu')).toHaveCount(0)
  await entriesGone(page)
}

const SIZES = {
  phone: { viewport: { width: 412, height: 915 }, isMobile: true, hasTouch: true },
  'two panes': { viewport: { width: 1280, height: 800 }, isMobile: false, hasTouch: false },
}

for (const [name, size] of Object.entries(SIZES))
  test.describe(name, () => {
    test.use({ ...size, reducedMotion: 'reduce' })

    test('from its page’s menu: the page goes on with the new one, and Back leads to the list', async ({ page }) => {
      await openList(page)
      await openPage(page)
      await pageMenu(page)
      await setLevel(page)
      await pageMenu(page)
      await restart(page)
      await expect(page).toHaveURL(NEW)
      await expect(page.getByRole('log', { name: 'Conversation' }).getByText('my earlier conversation is under Archived')).toBeVisible()
      await levelKept(page, pageMenu)
      await expect(page).toHaveURL(NEW)
      await page.goBack()
      await expect(page).toHaveURL(LIST)
      await expect(row(page)).toHaveAttribute('href', NEW)
    })

    test('from its row, no page of it open: the list has the new one, in one row, and stays', async ({ page }) => {
      await openList(page)
      await rowMenu(page)
      await setLevel(page)
      await rowMenu(page)
      await restart(page)
      await expect(page.locator('a[href*="/s/concierge"]')).toHaveCount(1)
      await expect(row(page)).toHaveAttribute('href', NEW)
      await expect(page).toHaveURL(LIST)
      await levelKept(page, rowMenu)
    })
  })

test.describe('two panes, its page beside the list', () => {
  test.use({ ...SIZES['two panes'], reducedMotion: 'reduce' })

  test('from its row: the page goes on with the new one, and Back leads to the list', async ({ page }) => {
    await openList(page)
    await openPage(page)
    await rowMenu(page)
    await restart(page)
    await expect(page).toHaveURL(NEW)
    await entriesGone(page)
    await page.goBack()
    await expect(page).toHaveURL(LIST)
  })
})
