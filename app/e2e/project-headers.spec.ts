import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

// A project's header in the list (grouped by project) is not drawn again when another session opens: what it does
// (put in order by its handle or its menu, folded, a new session by its "+") still does it, after some were opened.

const list = (page: Page) => page.locator('section[aria-label="Sessions"]')
const more = (page: Page) => list(page).getByRole('button', { name: /^More for / })
/** The projects, in the order shown. */
const projects = async (page: Page) =>
  (await more(page).evaluateAll((all) => all.map((b) => b.getAttribute('aria-label')!))).map((l) => l.slice(9))

/** Until nothing in the list slides any more (what spins goes on for ever). */
const settled = (page: Page) =>
  page.waitForFunction(() =>
    document.getAnimations().every((a) => a.playState !== 'running' || a.effect?.getComputedTiming().endTime === Infinity),
  )

async function openedTwo(page: Page) {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await openDemo(page)
  await expect(more(page).nth(2)).toBeVisible()
  const rows = list(page).locator('[data-row-link]:visible')
  for (const i of [1, 3]) {
    await rows.nth(i).click()
    await expect(rows.nth(i)).toHaveAttribute('aria-current', 'page')
  }
  await list(page).getByRole('heading', { level: 3 }).first().scrollIntoViewIfNeeded()
}

test('Move down and Move up, one after the other, each by the order as it is then', async ({ page }) => {
  await openedTwo(page)
  const [a, b, c, ...rest] = await projects(page)
  const move = async (project: string, how: string) => {
    await page.getByRole('button', { name: `More for ${project}`, exact: true }).click()
    await page.getByRole('menuitem', { name: how }).click()
  }
  await move(a!, 'Move down')
  await expect.poll(() => projects(page)).toEqual([b, a, c, ...rest])
  await move(a!, 'Move down')
  await expect.poll(() => projects(page)).toEqual([b, c, a, ...rest])
  await move(c!, 'Move up')
  await expect.poll(() => projects(page)).toEqual([c, b, a, ...rest])
})

const header = (page: Page, project: string) => list(page).getByRole('heading', { level: 3 }).filter({ hasText: project }).first()
const fold = (page: Page, project: string) => header(page, project).locator('button[aria-expanded]:not([aria-haspopup])')
async function foldAway(page: Page, project: string) {
  await fold(page, project).click()
  await expect(fold(page, project)).toHaveAttribute('aria-expanded', 'false')
}

/** Drags project `a` by its handle just past `b`, the next one, and lets go. */
async function dragPast(page: Page, a: string, b: string) {
  const handle = page.getByRole('button', { name: `Move ${a}`, exact: true })
  // The hover brings the header into view, and a list still held in place for a fold goes back: until the handle, which
  // shows on hover, is what lies under the pointer where it is drawn, three frames later too.
  await expect(async () => {
    await header(page, a).hover()
    await page.evaluate(async () => {
      for (let i = 0; i < 3; i++) await new Promise(requestAnimationFrame)
    })
    const reached = await handle.evaluate((el) => {
      const r = el.getBoundingClientRect()
      return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2))
    })
    expect(reached).toBe(true)
  }).toPass({ timeout: 10_000 })
  const from = (await handle.boundingBox())!
  const to = (await header(page, b).boundingBox())!
  const [x, y] = [from.x + from.width / 2, from.y + from.height / 2]
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x, y + 8, { steps: 4 })
  await page.mouse.move(x, to.y + to.height * 0.8, { steps: 10 })
  await expect(page.getByText(`${a} moved to place 2 of `)).toBeAttached() // a drop goes by the place last drawn
  await page.mouse.up()
}

test('dragged by its handle past the next one, a project stays there; the drop folds nothing', async ({ page }) => {
  await openedTwo(page)
  const [a, b, ...rest] = await projects(page)
  // Folded, so that the next one is near.
  for (const p of [a!, b!]) await foldAway(page, p)
  await settled(page) // the folds played
  await dragPast(page, a!, b!)
  await expect.poll(() => projects(page)).toEqual([b, a, ...rest])
  await expect(fold(page, a!)).toHaveAttribute('aria-expanded', 'false')
})

/** The list is held in place for the next fold for as long as `LONG`, not a quarter of a second: on a slow machine what
 *  comes next (a scroll, a drag) falls into it. The page's clock stands still from the click on. */
const LONG = 1500
const heldLong = (page: Page) =>
  page.evaluate((ms) => {
    const clock = performance.now.bind(performance)
    const stop = () => {
      const at = clock()
      performance.now = () => (clock() - at < ms ? at : clock())
    }
    addEventListener('click', stop, { capture: true, once: true })
  }, LONG)

test('a project dragged while the list is still held for a fold lands where it was let go', async ({ page }) => {
  await openedTwo(page)
  const [a, b, ...rest] = await projects(page)
  await foldAway(page, b!)
  await settled(page)
  await heldLong(page)
  await foldAway(page, a!)
  await settled(page)
  await dragPast(page, a!, b!)
  await expect.poll(() => projects(page)).toEqual([b, a, ...rest])
})

test('a header pressed by a finger while the list is held for a fold, and dragged without letting go, lands where it was let go', async ({
  browser,
}) => {
  const screen = { width: 832, height: 838 }
  const page = await openDemo(browser, '#/d/demo/s/docs', { viewport: screen, screen, hasTouch: true, isMobile: true })
  await expect(more(page).nth(2)).toBeVisible()
  const [a, b, ...rest] = await projects(page)
  await foldAway(page, b!)
  await settled(page)
  await heldLong(page)
  await foldAway(page, a!)
  await settled(page) // the fold played; the list is still held
  const at = (await fold(page, a!).boundingBox())!
  const to = (await header(page, b!).boundingBox())!
  const [x, y] = [at.x + 60, at.y + at.height / 2]
  const cdp = await page.context().newCDPSession(page)
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', y?: number) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: y === undefined ? [] : [{ x, y }] })
  await touch('touchStart', y)
  await expect(page.getByText(`Picked up ${a}, `)).toBeAttached() // held long enough: in hand
  const end = to.y + to.height * 0.8
  for (let i = 1; i <= 10; i++) await touch('touchMove', y + ((end - y) * i) / 10)
  await expect(page.getByText(`${a} moved to place 2 of `)).toBeAttached()
  await touch('touchEnd')
  await expect.poll(() => projects(page)).toEqual([b, a, ...rest])
  await page.context().close()
})

test('a scroll right after a fold is not undone', async ({ page }) => {
  await openedTwo(page)
  const [, b] = await projects(page)
  const scroller = list(page).locator('.overflow-y-auto').first()
  const top = () => scroller.evaluate((el) => el.scrollTop)
  await heldLong(page)
  await foldAway(page, b!)
  await settled(page)
  const before = await top()
  await page.mouse.wheel(0, 200)
  await expect.poll(top).toBeGreaterThan(before + 100)
  const there = await top()
  await page.waitForTimeout(LONG) // the hold's whole length
  expect(await top()).toBe(there)
})

test('its + asks for a new session in that project', async ({ page }) => {
  await openedTwo(page)
  const [, b] = await projects(page)
  await page.getByRole('button', { name: `New session in ${b}`, exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText(b!.split('/').pop()!)
})

test('a menu opened while a session clicked before is still loading stays in view when it comes', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 })
  await openDemo(page)
  await expect(more(page).nth(2)).toBeVisible()
  // The session's page comes only when let go (a slow network): what the click asks for from now on waits.
  let letGo = () => {}
  const held = new Promise<void>((resolve) => (letGo = resolve))
  let waiting = 0
  await page.route('**/src/**', async (route) => {
    waiting++
    await held
    await route.continue()
  })
  await list(page).locator('[data-row-link]:visible').nth(1).click()
  await expect.poll(() => waiting).toBeGreaterThan(0)
  // Meanwhile the reader goes on down the list and opens a project's menu there.
  const button = more(page).nth(2)
  const box = (await list(page).boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  for (let i = 0; i < 20 && ((await button.boundingBox())?.y ?? Infinity) > 500; i++) {
    await page.mouse.wheel(0, 150)
    await page.waitForTimeout(50)
  }
  await button.click()
  const item = page.getByRole('menuitem', { name: 'Move up' })
  await expect(item).toBeInViewport()
  const at = await button.boundingBox()
  letGo()
  await routeDrawn(page.locator('section:has(textarea) header h1'))
  await expect(list(page).locator('[aria-current="page"]')).toHaveCount(1)
  await page.waitForTimeout(300) // what its coming sets off
  await expect(item).toBeInViewport()
  expect((await button.boundingBox())!.y).toBeCloseTo(at!.y, 0)
})
