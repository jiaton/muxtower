// "Still running: 1 shell" under the conversation: one line at every width, and the conversation keeps its place as it
// comes and goes, at its end and where the reader scrolled up to.
import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

const ID = 'plan-launch'
const LONG = ['12 background shells', '3 background monitors', '14 background agents', '2 background tasks running']

const running = (page: Page, tasks: string[], id = ID) =>
  page.evaluate(
    ([id, background_tasks]) =>
      (window as unknown as { muxtowerClip: { mark: (id: string, patch: object) => void } }).muxtowerClip.mark(id, { background_tasks }),
    [id, tasks] as const,
  )
const line = (page: Page) => page.getByText(/^Still running:/)
const log = (page: Page) => page.getByRole('log', { name: 'Conversation' })
const left = (page: Page) => log(page).evaluate((el) => Math.round(el.scrollHeight - el.scrollTop - el.clientHeight))

for (const [width, height] of [
  [412, 915],
  [832, 838],
  [1440, 900],
] as const) {
  test(`it is one line at ${width} px, and moves nothing that is read`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await openDemo(page, `?clip&long=60#/d/demo/s/${ID}`)
    await expect(log(page)).toBeVisible()
    await expect(line(page)).toHaveCount(0)
    await expect.poll(() => left(page)).toBeLessThanOrEqual(1)

    // At the end: it stays at the end.
    await running(page, ['1 shell', '1 monitor'])
    await expect(line(page)).toHaveText('Still running: 1 shell, 1 monitor')
    const short = (await line(page).boundingBox())!
    await expect.poll(() => left(page)).toBeLessThanOrEqual(1)

    // A long one is cut, as tall as the short one, and nothing goes past the page.
    await running(page, LONG)
    await expect(line(page)).toContainText('12 background shells')
    const long = (await line(page).boundingBox())!
    expect(long.height).toBe(short.height)
    expect(long.x + long.width).toBeLessThanOrEqual(width)
    expect(await line(page).evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(width < 1440) // beside the list too
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await running(page, [])
    await expect(line(page)).toHaveCount(0)
    await expect.poll(() => left(page)).toBeLessThanOrEqual(1)

    // Scrolled up: what is read stays where it is.
    await log(page).hover()
    await page.mouse.wheel(0, -900)
    await expect.poll(() => left(page)).toBeGreaterThan(500)
    await page.waitForTimeout(400) // its rows measured
    const place = () =>
      log(page).evaluate((el) => {
        const top = el.getBoundingClientRect().top
        const row = [...el.querySelectorAll<HTMLElement>('[data-index]')].find((r) => r.getBoundingClientRect().bottom > top + 40)!
        return { row: row.dataset.index, at: Math.round(row.getBoundingClientRect().top - top) }
      })
    const before = await place()
    await running(page, ['1 shell'])
    await expect(line(page)).toBeVisible()
    await page.waitForTimeout(300)
    expect(await place()).toEqual(before)
    await running(page, [])
    await expect(line(page)).toHaveCount(0)
    await page.waitForTimeout(300)
    expect(await place()).toEqual(before)
  })
}

test('the terminal view, which draws it itself, does not have it', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '?clip#/d/demo/s/laptop~shop-api-ui')
  await page.getByRole('radio', { name: /^Conversation/ }).click()
  await running(page, ['1 shell'], 'laptop~shop-api-ui')
  await expect(line(page)).toBeInViewport()
  await page.getByRole('radio', { name: /^Terminal/ }).click()
  await expect(line(page)).not.toBeInViewport()
})
