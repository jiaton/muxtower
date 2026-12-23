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

/** What another device asks of the session, answered by the demo's hub. */
const post = (page: Page, path: string, body: object) =>
  page.evaluate(
    async ([url, sent]) => (await fetch(url!, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: sent })).status,
    [`${DEMO_DAEMON.url}/v1/sessions/web-app/${path}`, JSON.stringify(body)],
  )
/** The other screen's fit. */
const wider = (page: Page) => post(page, 'resize', { cols: 120, rows: 40 })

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

  expect(await wider(page)).toBe(204) // the other screen's fit
  await expect(offer(page)).toBeVisible()
  expect(await past(page)).toBeGreaterThan(100)
  await offer(page).tap()
  await expect(offer(page)).toBeHidden()
  await expect.poll(() => past(page)).toBeLessThanOrEqual(2)
  expect(await offers(page)).toBe(1)
})

test('scrolled up as output runs: a tap leaves none of the wide lines, and the offer stays away', async ({ page }) => {
  await openDemo(page, '#/d/demo/s/web-app')
  await watchOffers(page)
  await page.getByRole('radio', { name: 'Terminal' }).tap()
  await expect(terminal(page)).toBeVisible()
  const lines = () => terminal(page).locator('[data-lines] > *').count()
  const say = (text: string) => post(page, 'input', { text, enter: true })
  await page.waitForTimeout(2500) // its own first fit has gone, and settled
  expect(await wider(page)).toBe(204)
  // More than the screen's scrollback holds, so that each line after pushes one off its top.
  await say(Array.from({ length: 12_000 }, (_, i) => `word${i}`).join(' '))
  await page.waitForTimeout(3000) // its made-up reply too
  await terminal(page).evaluate((el) => (el.scrollTop = el.scrollHeight / 2))
  await page.waitForTimeout(300)
  const before = await lines()
  for (let i = 0; i < 4; i++) await say(`One more question, number ${i}, long enough to run well past the edge of a phone's screen`)
  await expect.poll(lines).toBeGreaterThan(before + 5) // kept above, while the reader is scrolled up
  await page.waitForTimeout(3000)
  await expect(offer(page)).toBeVisible()
  const shown = await offers(page)
  await offer(page).tap()
  await page.waitForTimeout(4000) // well past the time a fit takes to settle
  expect(await past(page)).toBeLessThanOrEqual(2)
  await expect(offer(page)).toBeHidden()
  expect(await offers(page)).toBe(shown)
})
