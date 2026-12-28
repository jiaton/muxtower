// The pinned sessions on a phone, a foldable folded, a window as narrow: one strip of tabs at the top of the list, on its page
// and in its drawer over an open session, whose own page has none.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

const PHONE = { viewport: { width: 412, height: 915 }, screen: { width: 412, height: 915 }, hasTouch: true, isMobile: true }
const EIGHT = ['web-app', 'laptop~infra', 'lead', 'pm', 'bill-lead', 'laptop~mobile-push', 'docs', 'nightly-train']

const list = (page: Page) => page.locator('[data-component="session list"]')
const strip = (page: Page) => page.getByRole('navigation', { name: 'Pinned sessions' })
const tab = (page: Page, id: string) => strip(page).locator(`[data-tab-id="demo/${id}"]`)
const tabIds = (page: Page) =>
  strip(page)
    .locator('[data-tab-id]')
    .evaluateAll((all) => all.map((el) => (el as HTMLElement).dataset.tabId!.replace('demo/', '')))
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"] [data-row-link]`).first()
const chosen = (page: Page) => list(page).locator('nav[aria-label="Projects"] a[data-current="true"]')
const heading = (page: Page) => page.locator('[data-component="session header"] h1')
const drawer = (page: Page) => page.getByRole('dialog', { name: 'Sessions' })
const back = (page: Page) => list(page).getByRole('button', { name: /^Back to/ })
const shownAt = (page: Page) => page.evaluate(() => location.hash)

async function open(browser: Browser, path: string, pins = 8) {
  const page = await (await browser.newContext(PHONE)).newPage()
  await page.addInitScript(
    (all) => {
      const key = 'muxtower-demo:muxtower.demo-pins'
      if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(Object.fromEntries(all.map((id) => [id, true]))))
    },
    EIGHT.slice(0, pins),
  )
  await openDemo(page, `?keep#${path}`)
  await expect(page.locator('[data-tab-id]')).toHaveCount(pins)
  return page
}
/** The list's drawer over the open session. */
async function openDrawer(page: Page) {
  await page
    .getByRole('button', { name: /^Show sessions/ })
    .first()
    .tap()
  await expect(drawer(page)).toBeVisible()
  await expect(strip(page)).toBeInViewport()
}

for (const pins of [3, 8])
  test(`${pins} pinned: one line at the top of the list, no Pinned group, each in its own project`, async ({ browser }) => {
    const page = await open(browser, '/', pins)
    const bar = (await strip(page).boundingBox())!
    expect([bar.x, bar.y, bar.width].map(Math.round)).toEqual([0, 0, 412])
    expect(bar.height).toBeLessThan(40)
    await expect(list(page).locator('section[aria-label="Pinned"]')).toHaveCount(0)
    await expect(row(page, 'web-app')).toHaveCount(1)
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
    const goesOn = await strip(page).evaluate((el) => el.firstElementChild!.scrollWidth > el.clientWidth)
    expect(goesOn).toBe(pins === 8)
    await page.context().close()
  })

test('a tab opens its session, in its group; Back is the list as it was; the session’s own page has no strip', async ({ browser }) => {
  const page = await open(browser, '/?chip=product')
  await routeDrawn(row(page, 'web-app'))
  await list(page).locator('[data-row]').last().scrollIntoViewIfNeeded()
  const box = list(page).locator('.overflow-y-auto').first()
  const place = await box.evaluate((el) => Math.round(el.scrollTop))
  expect(place).toBeGreaterThan(0)
  await tab(page, 'laptop~infra').tap()
  await routeDrawn(heading(page))
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await expect(strip(page)).toBeHidden()
  await page.goBack()
  await expect(chosen(page)).toHaveText(/^Product/)
  expect(await shownAt(page)).toBe('#/?chip=product')
  await expect.poll(() => box.evaluate((el) => Math.round(el.scrollTop))).toBe(place)
  await page.goForward()
  await expect(heading(page)).toHaveText('infra')
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await page.reload()
  await routeDrawn(heading(page))
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await page.context().close()
})

for (const [what, search] of [
  ['a search', 'chip=product&q=web'],
  ['another grouping', 'group=status'],
] as const)
  test(`a list with ${what} stays as it is`, async ({ browser }) => {
    const page = await open(browser, `/?${search}`)
    await tab(page, 'laptop~infra').tap()
    await routeDrawn(heading(page))
    expect(await shownAt(page)).toBe(`#/d/demo/s/laptop~infra?${search}`)
    await page.goBack()
    expect(await shownAt(page)).toBe(`#/?${search}`)
    await expect(back(page)).toHaveCount(0)
    await page.context().close()
  })

test('a row, of a pinned session too, leaves the group as it is', async ({ browser }) => {
  const page = await open(browser, '/')
  for (const id of ['web-app', 'shop-api']) {
    await row(page, id).tap()
    await expect(heading(page)).toHaveText(id)
    expect(await shownAt(page)).toBe(`#/d/demo/s/${id}`)
    await page.goBack()
    await expect(row(page, id)).toBeVisible()
  }
  await page.context().close()
})

test('in the drawer a tab opens its session in place of the one shown, in its group, and closes the drawer', async ({ browser }) => {
  const page = await open(browser, '/?chip=product')
  await tab(page, 'web-app').tap()
  await expect(heading(page)).toHaveText('web-app')
  await openDrawer(page)
  await expect(tab(page, 'web-app')).toHaveAttribute('data-tab-active', 'true')
  await tab(page, 'laptop~infra').tap()
  await expect(heading(page)).toHaveText('infra')
  await expect(drawer(page)).toBeHidden()
  expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  await page.goBack() // the page the drawer was opened on is gone: its own entry is stepped over
  await expect(chosen(page)).toHaveText(/^Product/)
  expect(await shownAt(page)).toBe('#/?chip=product')
  await page.context().close()
})

test('two tabs in the drawer one after the other, then Back: one step takes the reader to the list', async ({ browser }) => {
  const page = await open(browser, '/')
  await tab(page, 'web-app').tap()
  for (const [id, name] of [
    ['laptop~infra', 'infra'],
    ['docs', 'docs'],
  ] as const) {
    await openDrawer(page)
    await tab(page, id).tap()
    await expect(heading(page)).toHaveText(name)
    await expect(drawer(page)).toBeHidden()
  }
  await page.goBack()
  await expect(page).toHaveURL(/#\/(\?.*)?$/)
  await page.context().close()
})

test('the open session’s own tab: its group, if that is another; and the drawer closes', async ({ browser }) => {
  const page = await open(browser, '/d/demo/s/laptop~infra?chip=product')
  await routeDrawn(heading(page))
  for (let i = 0; i < 2; i++) {
    await openDrawer(page)
    await tab(page, 'laptop~infra').tap()
    await expect(drawer(page)).toBeHidden()
    expect(await shownAt(page)).toBe('#/d/demo/s/laptop~infra?chip=ops')
  }
  await page.context().close()
})

test('chosen folded, opened out before the list has come to it: the list is at its row, and stays', async ({ browser }) => {
  const page = await open(browser, '/?chip=product')
  await tab(page, 'laptop~infra').tap()
  await page.setViewportSize({ width: 832, height: 838 })
  await expect(row(page, 'laptop~infra')).toBeInViewport()
  await expect(chosen(page)).toHaveText(/^Ops/)
  const box = list(page).locator('.overflow-y-auto').first()
  const place = await box.evaluate((el) => el.scrollTop)
  await page.waitForTimeout(700)
  expect(await box.evaluate((el) => el.scrollTop)).toBe(place)
  await page.context().close()
})
