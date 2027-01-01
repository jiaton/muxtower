// A phone: what a finger does on the actions a swiped row shows. Through the browser's own touch input, which decides
// what is a tap, what a scroll, and what a click is on; jsdom knows nothing of these.
import { expect, test, type CDPSession, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'
import { keepFingerTimes, tellFingerTimes } from './finger-times'

test.afterEach(({ browser }, info) => tellFingerTimes(browser, info))

test.use({ viewport: { width: 412, height: 915 }, hasTouch: true, isMobile: true })

type At = { x: number; y: number }
/** `at`: when the finger did it (ms, as `Date.now()`); without it, when the browser comes to it. */
const touch = (cdp: CDPSession, type: 'touchStart' | 'touchMove' | 'touchEnd', touchPoints: At[], at?: number) =>
  cdp.send('Input.dispatchTouchEvent', { type, touchPoints, ...(at === undefined ? {} : { timestamp: at / 1000 }) })
const wait = (ms: number) => new Promise((next) => setTimeout(next, ms))

/** A finger pressed at `from`, moved by `dx`, `dy` in `steps` moves `ms` apart, and lifted there. Each touch has the time it
 *  is meant at: each waits for the page's answer to the one before, and a busy page would make a quick tap a long press. */
async function drag(cdp: CDPSession, from: At, dx: number, dy: number, { steps = 5, ms = 8 } = {}) {
  const start = Date.now()
  await touch(cdp, 'touchStart', [from], start)
  for (let i = 1; i <= steps; i++) {
    await touch(cdp, 'touchMove', [{ x: from.x + (dx * i) / steps, y: from.y + (dy * i) / steps }], start + (i - 1) * ms)
    await wait(ms)
  }
  await touch(cdp, 'touchEnd', [], start + steps * ms)
}

const list = (page: Page) => page.locator('[data-component="session list"]')
const row = (page: Page) =>
  list(page)
    .locator('[data-swipe-row]')
    .filter({ has: page.locator('a[href$="/s/shop-api"]') })
    .first()
const action = (page: Page, name: string) => row(page).getByRole('button', { name, exact: true })
/** What Archive asks before it archives. */
const asked = (page: Page) => page.getByRole('dialog', { name: /^Archive/ }).or(page.getByRole('alertdialog', { name: /^Archive/ }))

/** The list, on its page or in its drawer over an open session, with the row's actions shown. */
async function shown(page: Page, where: 'page' | 'drawer') {
  await keepFingerTimes(page)
  await openDemo(page, where === 'page' ? '#/' : '#/d/demo/s/web-app')
  if (where === 'drawer') {
    const show = page.getByRole('button', { name: /^Show sessions/ }).first()
    await routeDrawn(show)
    await show.tap()
    await expect(page.getByRole('dialog', { name: 'Sessions' })).toHaveCSS('translate', 'none') // done sliding
  }
  const cdp = await page.context().newCDPSession(page)
  await row(page).evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await open(page, cdp)
  await expect(action(page, 'Archive')).toBeVisible()
  return cdp
}

async function open(page: Page, cdp: CDPSession) {
  const box = (await row(page).boundingBox())!
  await drag(cdp, { x: 300, y: box.y + box.height / 2 }, -200, 2)
  await expect(row(page)).toHaveAttribute('data-swipe-open', 'true')
  await expect.poll(() => slid(page)).toBeLessThan(-150)
  let last = NaN
  await expect.poll(async () => last === (last = await slid(page))).toBe(true) // slid all the way
}
/** How far the row is slid off its actions. */
const slid = (page: Page) =>
  row(page).evaluate((el) => Math.round(el.lastElementChild!.getBoundingClientRect().left - el.getBoundingClientRect().left))

async function middle(page: Page, name: string): Promise<At> {
  const box = (await action(page, name).boundingBox())!
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 }
}

for (const where of ['page', 'drawer'] as const)
  for (const [dx, dy] of [
    [0, 0],
    [11, 2],
    [-11, -2],
    [15, -4],
    [-15, 4],
    [20, 3], // past what the browser itself still takes for a tap
    [-20, -3],
  ] as const)
    test(`in the list's ${where}, a tap on Archive whose finger drifts ${dx}, ${dy} asks to archive`, async ({ page }) => {
      const cdp = await shown(page, where)
      await drag(cdp, await middle(page, 'Archive'), dx, dy, { steps: 3 })
      await expect(asked(page)).toBeVisible()
      await wait(400) // a click of the browser's own, come late, would be on what was asked
      await expect(asked(page)).toBeVisible()
    })

test('the row stays where it is under a finger that only drifts on its actions', async ({ page }) => {
  const cdp = await shown(page, 'page')
  const at = await middle(page, 'Archive')
  const before = await slid(page)
  const start = Date.now()
  await touch(cdp, 'touchStart', [at], start)
  for (const [i, dx] of [6, 12, 18].entries()) {
    await touch(cdp, 'touchMove', [{ x: at.x + dx, y: at.y + 1 }], start + i * 30)
    await wait(30)
    expect(await slid(page)).toBe(before)
  }
  await touch(cdp, 'touchEnd', [], start + 90)
  await expect(asked(page)).toBeVisible()
})

test('an action held, then let go, is not run, and the actions stay open', async ({ page }) => {
  const cdp = await shown(page, 'page')
  for (const name of ['Archive', 'Hide']) {
    const at = await middle(page, name)
    const start = Date.now()
    await touch(cdp, 'touchStart', [at], start)
    await wait(700)
    await touch(cdp, 'touchEnd', [], start + 700)
    await wait(400)
    await expect(asked(page)).toHaveCount(0)
    await expect(row(page)).toHaveAttribute('data-swipe-open', 'true')
  }
  await drag(cdp, await middle(page, 'Archive'), 0, 0, { steps: 1 }) // and a tap after it counts
  await expect(asked(page)).toBeVisible()
})

test('a finger that leaves the action it pressed runs neither it nor the one beside it', async ({ page }) => {
  const cdp = await shown(page, 'page')
  const hide = (await action(page, 'Hide').boundingBox())!
  const archive = (await action(page, 'Archive').boundingBox())!
  const y = archive.y + archive.height / 2
  expect(Math.round(hide.x + hide.width)).toBe(Math.round(archive.x))
  for (const [from, dx] of [
    [archive.x + 5, -12], // Archive to Hide
    [archive.x - 5, 12], // Hide to Archive
  ] as const) {
    await drag(cdp, { x: from, y }, dx, 1, { steps: 3 })
    await wait(400)
    await expect(asked(page)).toHaveCount(0)
    await expect(action(page, 'Hide')).toBeVisible() // not hidden, and still open
    await expect(row(page)).toHaveAttribute('data-swipe-open', 'true')
  }
})

for (const [how, dx, pace] of [
  ['slow', 150, { steps: 25, ms: 16 }],
  // In one move: on a busy machine several would come slower than any flick.
  ['a short flick', 48, { steps: 1, ms: 0 }],
  ['a tilted flick', 60, { steps: 1, ms: 0 }],
] as const)
  test(`a swipe right on the actions closes them and runs none: ${how}`, async ({ page }) => {
    const cdp = await shown(page, 'page')
    const at = await middle(page, 'Hide')
    await drag(cdp, at, dx, how === 'a tilted flick' ? 55 : 3, pace)
    await expect(row(page)).not.toHaveAttribute('data-swipe-open', 'true')
    await expect.poll(() => slid(page)).toBe(0)
    await wait(400)
    await expect(asked(page)).toHaveCount(0)
    await expect(row(page)).toBeVisible()
  })

test('a swipe that comes back and ends on the action it began on runs none', async ({ page }) => {
  const cdp = await shown(page, 'page')
  const at = await middle(page, 'Archive')
  await touch(cdp, 'touchStart', [at])
  for (const dx of [-15, -30, -45, -30, -15, -4]) {
    await touch(cdp, 'touchMove', [{ x: at.x + dx, y: at.y + 1 }])
    await wait(16)
  }
  await wait(150)
  await touch(cdp, 'touchEnd', [])
  await wait(400)
  await expect(asked(page)).toHaveCount(0)
  await expect(row(page)).toBeVisible()
})

test('a tap on the row closes its actions, and opens nothing', async ({ page }) => {
  const cdp = await shown(page, 'page')
  const box = (await row(page).boundingBox())!
  await drag(cdp, { x: 40, y: box.y + box.height / 2 }, 0, 0, { steps: 1 })
  await expect(row(page)).not.toHaveAttribute('data-swipe-open', 'true')
  expect(await page.evaluate(() => location.hash)).not.toContain('/s/')
})

test('a finger that goes up from the actions scrolls the list, and runs none', async ({ page }) => {
  const cdp = await shown(page, 'page')
  const top = async () => (await row(page).boundingBox())!.y
  const before = await top()
  for (const dy of [-120, 90]) {
    const was = await top()
    await drag(cdp, await middle(page, 'Archive'), 6, dy, { steps: 12, ms: 16 })
    await expect.poll(async () => Math.sign((await top()) - was)).toBe(Math.sign(dy))
    await wait(500) // a fling of it over
  }
  expect(Math.abs((await top()) - before)).toBeLessThan(400)
  await expect(asked(page)).toHaveCount(0)
})
