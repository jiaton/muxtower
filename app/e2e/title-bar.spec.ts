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

/** How far what a tap or click lands on is the ⓘ, up and down and to the sides of its middle, within the bar; and which
 *  other controls of the bar are not reached at their middle or just inside their edges. */
const targets = (page: Page) =>
  bar(page).evaluate((header) => {
    const box = header.getBoundingClientRect()
    const info = header.querySelector<HTMLElement>('[aria-label="Session details"]')!
    const at = info.getBoundingClientRect()
    const [x, y] = [at.x + at.width / 2, at.y + at.height / 2]
    const lands = (el: Element, x: number, y: number) => el.contains(document.elementFromPoint(x, y))
    const reach = (dx: number, dy: number) => {
      let n = 0
      while (n < 60 && lands(info, x + dx * (n + 0.5), y + dy * (n + 0.5))) n++
      return n
    }
    const [up, down, left, right] = [reach(0, -1), reach(0, 1), reach(-1, 0), reach(1, 0)]
    const covered = [...header.querySelectorAll<HTMLElement>('button, a')].filter((el) => {
      const r = el.getBoundingClientRect()
      if (el === info || !r.height) return false
      const [cx, cy] = [r.x + r.width / 2, r.y + r.height / 2]
      return ![
        [cx, cy],
        [r.left + 1, cy],
        [r.right - 1, cy],
        [cx, r.top + 1],
        [cx, r.bottom - 1],
      ].every(([px, py]) => lands(el, px!, py!))
    })
    return {
      high: up + down,
      wide: left + right,
      inBar: y - up >= box.top && y + down <= box.bottom,
      covered: covered.map((el) => el.outerHTML.slice(0, 80)),
    }
  })

for (const [width, height, touch, least] of [
  [360, 800, true, 40],
  [832, 838, true, 40],
  [1440, 900, false, 24],
] as const)
  test(`the ⓘ in the title bar is a ${least} px target at ${width} px, over nothing beside it`, async ({ browser }) => {
    const viewport = { width, height }
    const page = await openDemo(browser, '#/d/demo/s/web-app', { viewport, screen: viewport, hasTouch: touch, isMobile: touch })
    await expect(page.getByRole('button', { name: 'Session details' })).toBeVisible()
    for (const text of ['100%', '130%']) {
      await page.addStyleTag({ content: `html { font-size: ${text} }` })
      await expect.poll(async () => (await targets(page)).high).toBeGreaterThanOrEqual(least)
      const now = await targets(page)
      expect(now.wide).toBeGreaterThanOrEqual(least)
      expect(now).toMatchObject({ inBar: true, covered: [] })
    }
    await page.context().close()
  })

test('a mouse still selects the title down to its lowest px, where the ⓘ stands under it', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '#/d/demo/s/web-app')
  const title = bar(page).locator('h1')
  await title.evaluate((el) => (el.firstChild!.nodeValue = 'A long title over the whole bar '.repeat(12)))
  const info = (await page.getByRole('button', { name: 'Session details' }).boundingBox())!
  const text = (await title.boundingBox())!
  expect(text.x + text.width).toBeGreaterThan(info.x + info.width) // the ⓘ is under it
  const y = text.y + text.height - 1
  await page.mouse.move(info.x + info.width / 2, y)
  await page.mouse.down()
  await page.mouse.move(info.x - 200, y, { steps: 5 })
  await page.mouse.up()
  expect((await page.evaluate(() => getSelection()!.toString())).length).toBeGreaterThan(5)
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
