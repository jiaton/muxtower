import { expect, test, type Page } from '@playwright/test'
import { DEMO_DAEMON } from '../src/demo/scenes/session'
import { openDemo } from './demo'

// Two screens on one session: each fits the pane to itself, so the wider one's lines run past the narrower one's edge.
// That one then offers "Fit width" (it never takes the pane back by itself), and a tap fits the pane to it again.

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })

const terminal = (page: Page) => page.locator('[data-component="terminal"]')
const past = (page: Page) => terminal(page).evaluate((el) => el.scrollWidth - el.clientWidth)
const offer = (page: Page) => page.getByRole('button', { name: 'Fit width' })

/** Counts, from now on, how often the offer comes up, however briefly. */
const watchOffers = (page: Page) =>
  page.evaluate(() => {
    const seen = Object.assign(window, { offers: 0 })
    let up = false
    new MutationObserver(() => {
      const now = [...document.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Fit width')
      if (now && !up) seen.offers++
      up = now
    }).observe(document.body, { childList: true, subtree: true })
  })
const offers = (page: Page) => page.evaluate(() => (window as unknown as { offers: number }).offers)

test('another screen makes the pane wider: Fit width comes up, and a tap fits it to this one again', async ({ page }) => {
  await openDemo(page, '#/d/demo/s/web-app')
  await watchOffers(page)
  await page.getByRole('radio', { name: 'Terminal' }).tap()
  await expect(terminal(page)).toBeVisible()
  await expect.poll(() => past(page)).toBeLessThanOrEqual(2)
  // Turned on its side and back: the pane follows, and nothing is offered on the way.
  await page.setViewportSize({ width: 844, height: 390 })
  await page.waitForTimeout(2500) // longer than a fit takes to settle: an offer would be up by then
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForTimeout(2500)
  await expect.poll(() => past(page)).toBeLessThanOrEqual(2)
  expect(await offers(page)).toBe(0)

  const wider = () =>
    page.evaluate(async (hub) => {
      const body = JSON.stringify({ cols: 120, rows: 40 })
      const headers = { 'Content-Type': 'application/json' }
      return (await fetch(`${hub}/v1/sessions/web-app/resize`, { method: 'POST', headers, body })).status
    }, DEMO_DAEMON.url)
  expect(await wider()).toBe(204) // the other screen's fit
  await expect(offer(page)).toBeVisible()
  expect(await past(page)).toBeGreaterThan(100)
  await offer(page).tap()
  await expect(offer(page)).toBeHidden()
  await expect.poll(() => past(page)).toBeLessThanOrEqual(2)
  expect(await offers(page)).toBe(1)
})
