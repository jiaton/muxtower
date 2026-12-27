// A page opened or loaded again at a session: its row stands whole in the list, and stays there, however late the owner's
// order of projects and the chips over the list come; a list the reader used meanwhile is left where they are.
import { expect, test, type Page } from '@playwright/test'
import { demoReady, openDemo } from './demo'

const PHONE = { viewport: { width: 412, height: 915 }, hasTouch: true, isMobile: true }
const UNFOLDED = { viewport: { width: 832, height: 838 }, hasTouch: true, isMobile: true }
const DESKTOP = { viewport: { width: 1440, height: 900 } }

const list = (page: Page) => page.locator('[data-component="session list"]')
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"]`)
const scroller = (page: Page) => list(page).locator('.overflow-y-auto').first()
const projects = (page: Page) =>
  list(page)
    .locator('section[aria-label^="acme/"]')
    .evaluateAll((all) => all.map((s) => s.getAttribute('aria-label')))

/** The answers the list is laid out by (`which`) wait until `letIn`, fail from then on (`then: 'fail'`), or never come. The
 *  demo answers in the page, by a `fetch` it sets: this one stands before it. */
async function holdBack(page: Page, { which = 'project-order|chip-groups', then = 'answer' } = {}) {
  await page.addInitScript(
    ([which, then]) => {
      const native = window.fetch
      let answer: typeof fetch | null = null
      const known = new Promise<void>((done) => addEventListener('let-in', () => done(), { once: true }))
      const held: typeof fetch = async (...asked) => {
        const url = asked[0] instanceof Request ? asked[0].url : String(asked[0])
        if (new RegExp(`/v1/(${which})$`).test(url)) {
          if (then === 'fail') throw new TypeError('Failed to fetch')
          await known
        }
        return answer!(...asked)
      }
      // What the demo falls back on is the browser's own, read before it sets its.
      Object.defineProperty(window, 'fetch', { get: () => (answer ? held : native), set: (f: typeof fetch) => void (answer = f) })
    },
    [which, then] as const,
  )
}
const letIn = async (page: Page) => {
  await page.evaluate(() => dispatchEvent(new Event('let-in')))
  await expect.poll(async () => (await projects(page))[0]).toBe('acme/web-app') // the owner's order, not by name
  await expect(list(page).getByText('Loading groups…')).toHaveCount(0)
}
/** Whole in the list's view now, and in each frame of the next half second. */
const staysWhole = (page: Page, id: string) =>
  row(page, id).evaluate(async (el) => {
    const box = el.closest('.overflow-y-auto')!
    for (const end = performance.now() + 500; performance.now() < end; await new Promise(requestAnimationFrame)) {
      const [r, b] = [el.getBoundingClientRect(), box.getBoundingClientRect()]
      if (r.top < b.top - 0.5 || r.bottom > b.bottom + 0.5) return `row ${r.top}..${r.bottom} in ${b.top}..${b.bottom}`
    }
    return 'whole'
  })

for (const [name, context] of [
  ['unfolded', UNFOLDED],
  ['desktop', DESKTOP],
] as const)
  for (const id of ['docs', 'nightly-train'])
    test(`${name}: the row of ${id} stands whole in the list once a page is opened, and loaded again`, async ({ browser }) => {
      const page = await (await browser.newContext(context)).newPage()
      await holdBack(page)
      await openDemo(page, `#/d/demo/s/${id}`)
      for (const again of [false, true]) {
        if (again) {
          await page.reload()
          await demoReady(page)
        }
        await expect(row(page, id)).toHaveCount(1)
        expect(await staysWhole(page, id)).toBe('whole')
        await letIn(page)
        await expect(row(page, id)).toBeInViewport({ ratio: 1 })
        expect(await staysWhole(page, id)).toBe('whole')
      }
    })

test('a phone: the row stands whole in the drawer over the session', async ({ browser }) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  await holdBack(page)
  await openDemo(page, '#/d/demo/s/nightly-train')
  await page.getByRole('button', { name: /^Show sessions/ }).tap()
  await expect(row(page, 'nightly-train')).toBeInViewport({ ratio: 1 })
  await letIn(page)
  await expect(row(page, 'nightly-train')).toBeInViewport({ ratio: 1 })
  expect(await staysWhole(page, 'nightly-train')).toBe('whole')
})

const anchoring = (page: Page) => scroller(page).evaluate((el) => el.style.overflowAnchor)

for (const then of ['fail', 'never come'])
  test(`the list is not held for good when the answers it waits for ${then}`, async ({ page }) => {
    await page.setViewportSize(DESKTOP.viewport)
    await holdBack(page, { then })
    await openDemo(page, '#/d/demo/s/nightly-train')
    await expect(row(page, 'nightly-train')).toBeInViewport({ ratio: 1 })
    expect(await anchoring(page)).toBe('none')
    await expect.poll(() => anchoring(page), { timeout: 15_000 }).toBe('')
    await expect(row(page, 'nightly-train')).toBeInViewport({ ratio: 1 })
  })

test('a list the keyboard went into meanwhile is not pulled back', async ({ page }) => {
  await page.setViewportSize(DESKTOP.viewport)
  await holdBack(page)
  await openDemo(page, '#/d/demo/s/nightly-train')
  await expect(row(page, 'nightly-train')).toBeInViewport({ ratio: 1 })
  await list(page).getByRole('searchbox').or(list(page).getByRole('textbox')).first().click()
  const inList = () => scroller(page).evaluate((el) => el.contains(document.activeElement))
  for (let i = 0; i < 40 && !(await inList()); i++) await page.keyboard.press('Tab')
  expect(await inList()).toBe(true)
  await expect(row(page, 'nightly-train')).not.toBeInViewport() // the browser went to what has the focus
  await letIn(page)
  await page.waitForTimeout(500)
  await expect(row(page, 'nightly-train')).not.toBeInViewport()
})

test('what the reader scrolled to meanwhile stays under their eyes', async ({ page }) => {
  await page.setViewportSize(DESKTOP.viewport)
  await holdBack(page)
  await openDemo(page, '#/d/demo/s/nightly-train')
  await expect(row(page, 'nightly-train')).toBeInViewport({ ratio: 1 })
  await scroller(page).hover()
  await page.mouse.wheel(0, -5000)
  await expect.poll(() => scroller(page).evaluate((el) => el.scrollTop)).toBe(0)
  await letIn(page)
  await page.waitForTimeout(500)
  await expect(row(page, 'nightly-train')).not.toBeInViewport()
})

/** From the first frame that shows any project: the order of the first three, each time it changes. */
const watchOrder = (page: Page) =>
  page.addInitScript(() => {
    const seen: string[] = []
    Object.assign(window, { ordersSeen: seen })
    const look = () => {
      const all = [...document.querySelectorAll('[data-component="session list"] section[aria-label]')].map((s) =>
        s.getAttribute('aria-label'),
      )
      const now = all.slice(0, 3).join(' ')
      if (now && now !== seen.at(-1)) seen.push(now)
      requestAnimationFrame(look)
    }
    requestAnimationFrame(look)
  })
const ordersSeen = (page: Page) => page.evaluate(() => (window as never as { ordersSeen: string[] }).ordersSeen)
const OWNERS = 'acme/web-app acme/shop-api acme/infra'

for (const [name, context] of [
  ['unfolded', UNFOLDED],
  ['phone', PHONE],
  ['desktop', DESKTOP],
] as const)
  test(`${name}: the projects are drawn in the owner's order from the first when the hub answers in time`, async ({ browser }) => {
    const page = await (await browser.newContext(context)).newPage()
    await watchOrder(page)
    await openDemo(page, name === 'phone' ? '' : '#/d/demo/s/docs')
    await expect(row(page, 'docs')).toHaveCount(1)
    expect(await ordersSeen(page)).toEqual([OWNERS])
  })

for (const [name, context] of [
  ['unfolded', UNFOLDED],
  ['desktop', DESKTOP],
] as const)
  test(`${name}: the projects are drawn in the owner's order from the first, once a device has seen it`, async ({ browser }) => {
    const page = await (await browser.newContext(context)).newPage()
    await watchOrder(page)
    await holdBack(page)
    await openDemo(page, '?keep#/d/demo/s/docs')
    await letIn(page)
    // Changed here: what this device keeps. The demo's hub starts anew at each load, as if another device had changed it back.
    await list(page).getByRole('button', { name: 'More for acme/web-app', exact: true }).click()
    await page.getByRole('menuitem', { name: 'Move down' }).click()
    await expect.poll(async () => (await projects(page))[0]).toBe('acme/shop-api')

    await page.reload()
    await demoReady(page)
    await expect(row(page, 'docs')).toBeInViewport({ ratio: 1 })
    const kept = 'acme/shop-api acme/web-app acme/infra'
    expect(await ordersSeen(page)).toEqual([kept]) // the hub has not answered yet
    await letIn(page)
    expect(await ordersSeen(page)).toEqual([kept, OWNERS]) // it has: its order wins
    expect(await staysWhole(page, 'docs')).toBe('whole')

    await page.reload()
    await demoReady(page)
    await letIn(page)
    expect(await ordersSeen(page)).toEqual([OWNERS]) // the same: nothing changes places
    expect(await staysWhole(page, 'docs')).toBe('whole')
  })

for (const [what, kept] of [
  ['damaged', '{"state":{"byDaemon":7,"orders":{"demo":["acme/infra",3]}},"version":1}'],
  [
    'old, naming projects that are gone, one twice',
    '{"state":{"byDaemon":{},"orders":{"demo":["gone/one","acme/infra","gone/two","acme/infra"]}},"version":1}',
  ],
] as const)
  test(`a kept order that is ${what} hides, doubles and loses no project`, async ({ page }) => {
    await page.setViewportSize(DESKTOP.viewport)
    await page.addInitScript((value) => localStorage.setItem('muxtower-demo:muxtower.chip-groups', value), kept)
    await holdBack(page)
    await openDemo(page, '?keep#/d/demo/s/docs')
    await expect(row(page, 'docs')).toHaveCount(1)
    const before = await projects(page)
    expect(before[0]).toBe(what === 'damaged' ? 'acme/billing' : 'acme/infra')
    await letIn(page)
    const after = await projects(page)
    expect([...before].sort()).toEqual([...after].sort())
    expect(new Set(before).size).toBe(before.length)
  })
