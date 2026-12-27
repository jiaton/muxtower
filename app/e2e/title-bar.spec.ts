import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

const bar = (page: Page) => page.locator('[data-component="session header"]')
/** The bar's height, and what of it sticks out over or under it, or is cut. */
const measured = (page: Page) =>
  bar(page).evaluate((header) => {
    const box = header.getBoundingClientRect()
    const all = [...header.querySelectorAll<HTMLElement>('h1, button, [data-component="session meta"], [data-component="session meta"] *')]
    return {
      height: Math.round(box.height),
      out: all
        .filter(
          (el) =>
            el.getBoundingClientRect().height &&
            (el.getBoundingClientRect().top < box.top || el.getBoundingClientRect().bottom > box.bottom),
        )
        .map((el) => el.outerHTML.slice(0, 80)),
      cut: all
        .filter((el) => el.scrollHeight > el.clientHeight + 1 && getComputedStyle(el).overflowY === 'hidden')
        .map((el) => el.outerHTML.slice(0, 80)),
    }
  })

for (const [width, height, touch] of [
  [360, 800, true],
  [832, 838, true],
  [1440, 900, false],
] as const)
  test(`the open session's title bar is 52 px and its rule at ${width} px, and grows with the text`, async ({ browser }) => {
    const viewport = { width, height }
    const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport, screen: viewport, hasTouch: touch, isMobile: touch })
    await expect(bar(page)).toBeVisible()
    await expect.poll(() => measured(page)).toEqual({ height: 53, out: [], cut: [] })
    await page.addStyleTag({ content: 'html { font-size: 150% }' }) // a larger text size
    await expect.poll(async () => (await measured(page)).height).toBeGreaterThan(70)
    expect(await measured(page)).toMatchObject({ out: [], cut: [] })
    await page.context().close()
  })
