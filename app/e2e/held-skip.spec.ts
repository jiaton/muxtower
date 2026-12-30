import { expect, test } from '@playwright/test'
import { openDemo } from './demo'

// The held line has three buttons while a question can be skipped: they go to a next line, whole, and push nothing out.
for (const [width, height] of [
  [320, 700],
  [412, 915],
  [832, 838],
  [1440, 900],
] as const) {
  test(`the buttons of a held message stay inside at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    await openDemo(page, '?prompt=single&held=2#/d/demo/s/shop-api')
    const skip = page.getByRole('button', { name: 'Skip question and send' })
    await expect(skip).toHaveCount(2)
    for (const name of ['Skip question and send', 'Type it into the dialog now']) {
      for (const button of await page.getByRole('button', { name }).all()) {
        const fits = await button.evaluate((el) => {
          const row = el.parentElement!.getBoundingClientRect()
          const box = el.getBoundingClientRect()
          return box.left >= row.left - 1 && box.right <= Math.min(row.right, innerWidth) + 1 && el.scrollWidth <= el.clientWidth + 1
        })
        expect(fits).toBe(true)
      }
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}
