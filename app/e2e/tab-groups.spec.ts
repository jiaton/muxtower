// A chosen tab chooses the group of projects its session is in: the group's chip and the session's row both in view, in one
// step, with a mouse, a finger or a key.
import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'
import { holdBack } from './hold-back'

const UNFOLDED = { viewport: { width: 832, height: 838 }, screen: { width: 832, height: 838 }, hasTouch: true, isMobile: true }
const DESKTOP = { viewport: { width: 1440, height: 900 } }
const BOTH = [
  ['unfolded', UNFOLDED],
  ['desktop', DESKTOP],
] as const
const IDS = ['web-app', 'shop-api', 'laptop~infra', 'docs-site', 'pm']

const list = (page: Page) => page.locator('[data-component="session list"]')
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"]`)
const tab = (page: Page, id: string) => page.locator(`[data-tab-id="demo/${id}"]`).getByRole('link')
const chips = (page: Page) => page.locator('nav[aria-label="Projects"]')
const chosen = (page: Page) => chips(page).locator('a[data-current="true"]')
const back = (page: Page) => list(page).getByRole('button', { name: /^Back to/ })
const settled = (page: Page) => page.waitForTimeout(700)

const keepPins = (page: Page, ids = IDS) =>
  page.addInitScript(
    (pins) => localStorage.setItem('muxtower-demo:muxtower.demo-pins', pins),
    JSON.stringify(Object.fromEntries(ids.map((id) => [id, true]))),
  )
const choose = async (page: Page, id: string) => {
  if (page.viewportSize()!.width === UNFOLDED.viewport.width) await tab(page, id).tap()
  else await tab(page, id).click()
  await expect(row(page, id).locator('[aria-current="page"]')).toBeVisible()
}

for (const [name, context] of BOTH) {
  test(`${name}: a tab takes the list to its group, and stays in the chosen one that holds it`, async ({ browser }) => {
    const page = await (await browser.newContext(context)).newPage()
    await keepPins(page)
    await openDemo(page, '?keep&sessions=60#/d/demo/s/nightly-train')
    await routeDrawn(tab(page, 'web-app'))
    for (const [id, group] of [
      ['web-app', 'Product'],
      ['laptop~infra', 'Ops'],
      ['shop-api', 'Product'],
      ['pm', 'Product'], // of a project of the chosen group, though a PM too
      ['docs-site', null],
      ['web-app', 'Product'],
    ] as const) {
      await choose(page, id)
      if (group) await expect(chosen(page)).toHaveText(new RegExp(`^${group}`))
      else await expect(chosen(page)).toHaveCount(0)
      await settled(page)
      await expect(row(page, id)).toBeInViewport({ ratio: 1 })
      if (group) await expect(chosen(page)).toBeInViewport({ ratio: 1 })
      if (group) await expect(back(page)).toHaveCount(0)
      else await expect(back(page)).toHaveText('Back to Product')
    }
    await chips(page).getByRole('link', { name: /^PMs/ }).click()
    await expect(chosen(page)).toHaveText(/^PMs/)
    await choose(page, 'pm')
    await expect(chosen(page)).toHaveText(/^PMs/)
  })

  test(`${name}: by groups kept from last time while the hub is slow, the chip scrolled into view, and no jump when it answers`, async ({
    browser,
  }) => {
    const page = await (await browser.newContext(context)).newPage()
    await keepPins(page)
    const groups = ['Alpha', 'Beta', 'Gamma', 'Delta', 'Epsilon', 'Zeta'].map((n) => ({
      id: n,
      name: `Group ${n}`,
      projects: [],
      sessions: [],
    }))
    const kept = [...groups, { id: 'product', name: 'The very last', projects: ['acme/web-app'], sessions: [] }]
    await page.addInitScript(
      (value) => localStorage.setItem('muxtower-demo:muxtower.chip-groups', value),
      JSON.stringify({ state: { byDaemon: { demo: kept }, orders: {} }, version: 1 }),
    )
    await holdBack(page, { which: 'chip-groups' })
    await openDemo(page, '?keep#/d/demo/s/docs')
    await routeDrawn(tab(page, 'web-app'))
    await expect(chips(page).getByRole('link', { name: /^The very last/ })).not.toBeInViewport()
    await choose(page, 'web-app')
    await expect(chosen(page)).toHaveText(/^The very last/)
    await expect(chosen(page)).toBeInViewport({ ratio: 1 })
    await settled(page)
    const at = () => row(page, 'web-app').evaluate((el) => Math.round(el.getBoundingClientRect().top))
    const before = await at()
    await page.evaluate(() => dispatchEvent(new Event('let-in')))
    await expect(chosen(page)).toHaveText(/^Product/)
    await settled(page)
    expect(await at()).toBe(before)
    await expect(page).toHaveURL(/\/s\/web-app.*chip=product/)
  })
}

test('no groups known, none kept: All sessions, and nothing jumps when they come', async ({ browser }) => {
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  await holdBack(page, { which: 'chip-groups' })
  await openDemo(page, '?keep#/d/demo/s/docs')
  await routeDrawn(tab(page, 'web-app'))
  await choose(page, 'web-app')
  await page.evaluate(() => dispatchEvent(new Event('let-in')))
  await expect(chips(page).getByRole('link', { name: /^Product/ })).toBeVisible()
  await settled(page)
  await expect(chosen(page)).toHaveCount(0)
  await expect(row(page, 'web-app')).toBeInViewport({ ratio: 1 })
  await expect(page).toHaveURL(/\/s\/web-app/)
})

test('unfolded: the way back to another grouping of a long-named group says the grouping whole', async ({ browser }) => {
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  const groups = [{ id: 'long', name: 'A group with a rather long name, forty c', projects: ['acme/web-app'], sessions: [] }]
  await page.addInitScript(
    (value) => localStorage.setItem('muxtower-demo:muxtower.chip-groups', value),
    JSON.stringify({ state: { byDaemon: { demo: groups }, orders: {} }, version: 1 }),
  )
  await holdBack(page, { which: 'chip-groups' })
  await openDemo(page, '?keep#/d/demo/s/web-app?group=status&chip=long&end=1')
  await routeDrawn(tab(page, 'web-app')) // `end`: on its way in, the demo's own last word takes `?keep` with it
  await choose(page, 'web-app')
  await expect(back(page)).toHaveText('Back to A group with a rather long name, forty c, by status')
  const said = back(page).getByText(', by status')
  await expect(said).toBeInViewport({ ratio: 1 })
  const [pill, box] = [(await list(page).locator('[data-component="list aside"]').boundingBox())!, (await list(page).boundingBox())!]
  expect(pill.x + pill.width).toBeLessThanOrEqual(box.x + box.width)
})
