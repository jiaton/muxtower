// The list goes with a chosen tab: what it showed put aside, the tab's project unfolded at the top, all in one step (seen
// frame by frame).
import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

const IDS = ['web-app', 'shop-api', 'docs', 'nightly-train', 'laptop~dotfiles']
const list = (page: Page) => page.locator('[data-component="session list"]')
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"]`)
const tab = (page: Page, id: string) => page.locator(`[data-tab-id="demo/${id}"]`).getByRole('link')

/** Pinned by hand, with no knob in the address: a hash address's search would take the knob for its own last word. */
async function pinByHand(page: Page, ids: string[], at = '#/d/demo/s/docs') {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, at)
  for (const id of ids) {
    await row(page, id).locator('[data-row-link]').first().click({ button: 'right' })
    await page.getByRole('menuitem', { name: /^Pin/ }).click()
    await routeDrawn(tab(page, id))
  }
}

async function openPinned(page: Page, { knobs = '' } = {}) {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.addInitScript(
    (pins) => localStorage.setItem('muxtower-demo:muxtower.demo-pins', pins),
    JSON.stringify(Object.fromEntries(IDS.map((id) => [id, true]))),
  )
  await openDemo(page, `?keep${knobs}#/d/demo/s/docs`)
  await routeDrawn(tab(page, 'web-app'))
}

type Watch = { seen: (number | null)[][]; on: boolean }
/** Notes, in every frame, where these stand on the screen; `stop` gives each run of equal frames once. */
async function watch(page: Page, selectors: string[]) {
  const watched = await page.evaluateHandle((all) => {
    const w: Watch = { seen: [], on: true } // its own: the last frame of an earlier one is not written here
    const look = () => {
      w.seen.push(all.map((s) => document.querySelector(s)?.getBoundingClientRect().top ?? null).map((n) => n && Math.round(n)))
      if (w.on) requestAnimationFrame(look)
    }
    look()
    return w
  }, selectors)
  return () =>
    watched.evaluate((w) => {
      w.on = false
      return w.seen.filter((s, i) => !i || JSON.stringify(s) !== JSON.stringify(w.seen[i - 1]))
    })
}
const group = (name: string) => `[data-component="session list"] section[aria-label="${name}"]`
const settled = (page: Page) => page.waitForTimeout(700) // past a row's slide and a fold

test('a search is put aside for the chosen tab, and one click brings it back', async ({ page }) => {
  await pinByHand(page, ['web-app', 'shop-api'])
  await list(page).getByRole('searchbox').fill('page')
  await expect(row(page, 'docs')).toHaveCount(0)
  await tab(page, 'shop-api').click()
  await expect(row(page, 'shop-api').locator('[aria-current="page"]')).toBeVisible()
  await expect(list(page).getByRole('searchbox')).toHaveValue('')
  await expect(page).not.toHaveURL(/q=page/)
  await list(page).getByRole('button', { name: 'Back to “page”' }).click()
  await expect(list(page).getByRole('searchbox')).toHaveValue('page')
  await expect(page).toHaveURL(/\/s\/shop-api/)
})

test('by the keyboard too: session and group go together, also Back and Forward, and the search put aside stays one click away', async ({
  page,
}) => {
  const chosen = page.locator('nav[aria-label="Projects"] a[data-current="true"]')
  const back = list(page).getByRole('button', { name: 'Back to “page”' })
  await pinByHand(page, ['web-app', 'laptop~infra'])
  await list(page).getByRole('searchbox').fill('page')
  await expect(page).toHaveURL(/q=page/)
  for (const [id, group] of [
    ['web-app', /^Product/],
    ['laptop~infra', /^Ops/],
  ] as const) {
    await tab(page, id).press('Enter')
    await expect(chosen).toHaveText(group)
    await expect(row(page, id).locator('[aria-current="page"]')).toBeVisible()
    await expect(back).toBeVisible()
  }
  await page.goBack()
  await expect(page).toHaveURL(/\/s\/web-app/)
  await expect(chosen).toHaveText(/^Product/)
  await expect(row(page, 'web-app').locator('[aria-current="page"]')).toBeVisible()
  await page.goForward()
  await expect(page).toHaveURL(/\/s\/laptop~infra/)
  await expect(chosen).toHaveText(/^Ops/)
  await back.click()
  await expect(list(page).getByRole('searchbox')).toHaveValue('page')
  await expect(page).toHaveURL(/\/s\/laptop~infra/)
})

for (const id of ['laptop~dotfiles', 'web-app'])
  test(`from another grouping the list goes to ${id} in its project, and stays there while its row slides`, async ({ page }) => {
    await pinByHand(page, [id], '#/d/demo/s/docs?group=status')
    await page.setViewportSize({ width: 1440, height: 420 })
    const idle = list(page).locator('section[aria-label="Idle"]')
    await expect(idle).toHaveCount(1)
    await settled(page)
    await tab(page, id).click()
    await expect(row(page, id).locator('[aria-current="page"]')).toBeAttached()
    await expect(idle).toHaveCount(0)
    await settled(page)
    await expect(row(page, id)).toBeInViewport({ ratio: 1 })
    await list(page)
      .getByRole('button', { name: /^Back to All sessions, by status/ })
      .click()
    await expect(idle).toHaveCount(1)
  })

test('a session far down a project of ten or more comes wholly into view', async ({ page }) => {
  await openPinned(page, { knobs: '&sessions=60' })
  await settled(page)
  const ids = await page
    .locator(`${group('acme/shop-api')} [data-row]`)
    .evaluateAll((all) => all.map((el) => el.getAttribute('data-row')!.split('/')[1]!))
  expect(ids.length).toBeGreaterThanOrEqual(10)
  const last = ids.at(-1)!
  await row(page, last).locator('[data-row-link]').click() // a tab of its own
  await routeDrawn(tab(page, last))
  for (const width of [1440, 1180])
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.setViewportSize({ width, height: 900 })
      await page.emulateMedia({ colorScheme })
      await tab(page, 'web-app').click()
      await settled(page)
      await expect(row(page, last)).not.toBeInViewport()
      await tab(page, last).click()
      await settled(page)
      await expect(row(page, last).locator('[aria-current="page"]')).toBeVisible()
      const [at, body] = [await row(page, last).boundingBox(), await list(page).locator('.overflow-y-auto').first().boundingBox()]
      expect(at!.y, `${width} ${colorScheme}`).toBeGreaterThanOrEqual(body!.y)
      expect(at!.y + at!.height, `${width} ${colorScheme}`).toBeLessThanOrEqual(body!.y + body!.height + 1)
    }
})

test('to another project in one step: its head never drawn on its way, folded or not', async ({ page }) => {
  await openPinned(page)
  await tab(page, 'shop-api').click()
  await settled(page)
  const body = await list(page).locator('.overflow-y-auto').first().boundingBox()
  for (const [id, name, fold] of [
    ['web-app', 'acme/web-app', false],
    ['shop-api', 'acme/shop-api', false],
    ['web-app', 'acme/web-app', true],
  ] as const) {
    if (fold) {
      await list(page).locator(`section[aria-label="${name}"] h3 [aria-expanded]`).first().click()
      await settled(page)
    }
    // Its head, its session's row and the head after it: a height still on its way moves one of the last two.
    const stop = await watch(page, [group(name), `[data-component="session list"] [data-row="demo/${id}"]`, `${group(name)} + section`])
    await tab(page, id).click()
    await expect(row(page, id).locator('[aria-current="page"]')).toBeVisible()
    await settled(page)
    const seen = await stop()
    expect(seen.length, `${name}: ${JSON.stringify(seen)}`).toBeLessThanOrEqual(2) // before, and where they stay
    // The head at the top, or as far past it as the session's row needs, which then ends where the view does.
    const [head, at] = [seen.at(-1)![0]! - body!.y, (await row(page, id).boundingBox())!]
    if (id === 'shop-api') expect(head).toBeLessThan(-1)
    expect(Math.abs(id === 'shop-api' ? at.y + at.height - (body!.y + body!.height) : head)).toBeLessThanOrEqual(1)
    await expect(row(page, id)).toBeInViewport({ ratio: 1 })
  }
})
