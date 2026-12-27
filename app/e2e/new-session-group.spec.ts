// The form for a new session leaves the chosen group of projects as it is: opened from a project's "+" or the one at the
// top, left by Escape, its Close or Back, and after the session has started. Chip, count, rows and address say the same.
import { expect } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'

const at = (width: number) => ({ viewport: { width, height: 838 }, screen: { width, height: 838 }, hasTouch: true, isMobile: true })

for (const [name, width, from] of [
  ['beside a session, its tab chosen', 832, 'tab'],
  ['beside a session, the chip chosen', 832, 'chip'],
  ['on a phone', 360, 'chip'],
] as const)
  test(`the form for a new session keeps the chosen group: ${name}`, async ({ browser }) => {
    test.setTimeout(60_000)
    const page = await openDemo(browser, width === 360 ? '?pins' : '?pins#/d/demo/s/docs', at(width))
    const list = page.locator('[data-component="session list"]')
    const chips = page.locator('nav[aria-label="Projects"]')
    const product = chips.getByRole('link', { name: /^Product/ })
    if (from === 'tab') {
      const tab = page.locator('[data-tab-id="demo/web-app"]').getByRole('link')
      await routeDrawn(tab)
      await tab.tap()
    } else await product.tap()
    await expect(product).toHaveAttribute('data-current', 'true')
    const rows = await list.locator('[data-row]').count()
    const kept = async (more = 0) => {
      await expect(chips.locator('a[data-current="true"]')).toHaveText(`Product${rows + more}`)
      await expect(list.locator('[data-row]')).toHaveCount(rows + more)
      expect(new URLSearchParams(page.url().split('#')[1]!.split('?')[1]).get('chip')).toBe('product')
    }
    await kept()
    const form = page.getByRole('dialog', { name: 'New session' })
    const project = list.getByRole('button', { name: /^New session in/ }).first()
    for (const plus of [project, page.getByRole('button', { name: 'New session', exact: true }).first()])
      for (const leave of [
        () => page.keyboard.press('Escape'),
        () => form.getByRole('button', { name: 'Close' }).tap(),
        () => page.goBack(),
      ]) {
        await plus.tap()
        await expect(form).toBeVisible()
        await leave()
        await expect(form).toBeHidden()
        await page.waitForTimeout(150) // the form's entry in the history, taken back after it
        await kept()
      }
    await project.tap()
    await form.getByRole('button', { name: 'Start', exact: true }).tap()
    await expect(page).toHaveURL(/\/s\/new-1/)
    if (width === 360) await page.goBack()
    await kept(1)
  })
