// The list goes with a chosen tab: what it showed put aside, the tab's project unfolded at the top with its team a line
// each, all in one step (seen frame by frame), and a row clicked in it staying under the pointer.
import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

const IDS = ['web-app', 'shop-api', 'docs', 'old-1', 'nightly-train', 'laptop~dotfiles']
const list = (page: Page) => page.locator('[data-component="session list"]')
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"]`)
const tab = (page: Page, id: string) => page.locator(`[data-tab-id="demo/${id}"]`).getByRole('link')

async function openWithTabs(page: Page, knobs = '') {
  await page.setViewportSize({ width: 1440, height: 900 })
  const tabs = IDS.map((sessionId) => ({ daemonId: 'demo', sessionId }))
  await page.addInitScript(
    (kept) => localStorage.setItem('muxtower-demo:muxtower.session-tabs', kept),
    JSON.stringify({ state: { enabled: true, tabs, activeKey: null }, version: 1 }),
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
  // Its tabs opened here, not kept from before: `?keep` would end up in the demo's search text.
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '#/d/demo/s/docs')
  await row(page, 'shop-api').locator('[data-row-link]').click()
  await routeDrawn(tab(page, 'shop-api'))
  await row(page, 'web-app').locator('[data-row-link]').click()
  await expect(tab(page, 'web-app')).toHaveAttribute('aria-current', 'page')
  await list(page).getByRole('searchbox').fill('page')
  await expect(row(page, 'docs')).toHaveCount(0)
  await tab(page, 'shop-api').click()
  await expect(row(page, 'shop-api').locator('[aria-current="page"]')).toBeVisible()
  await expect(list(page).getByRole('searchbox')).toHaveValue('')
  await expect(page).not.toHaveURL(/q=page/)
  // Its team: a line each, but for the open one.
  const team = list(page).locator('section[aria-label="acme/shop-api"]')
  await expect(team.locator('[data-one-line]').first()).toBeVisible()
  await expect(row(page, 'shop-api').locator('[data-one-line]')).toHaveCount(0)
  await expect(list(page).locator('section[aria-label="acme/infra"] [data-one-line]')).toHaveCount(0)
  // One that waits for an approval is not answered from a line.
  await expect(team.locator('[data-one-line]').getByRole('button', { name: /^(Allow|Approve|Yes|Deny|No)/ })).toHaveCount(0)
  await list(page).getByRole('button', { name: 'Back to “page”' }).click()
  await expect(list(page).getByRole('searchbox')).toHaveValue('page')
  await expect(page).toHaveURL(/\/s\/shop-api/)
  await expect(list(page).locator('[data-one-line]')).toHaveCount(0)
})

test('to another project in one step: its head never drawn on its way, folded or not', async ({ page }) => {
  await openWithTabs(page)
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
    expect(Math.abs(seen.at(-1)![0]! - Math.round(body!.y))).toBeLessThanOrEqual(1)
    await expect(row(page, id)).toBeInViewport({ ratio: 1 })
  }
})

/** Clicks a one-line row with the mouse: in no frame does it leave its place. */
async function staysPut(page: Page, id: string) {
  const top = (await row(page, id).boundingBox())!.y
  const stop = await watch(page, [`[data-component="session list"] [data-row="demo/${id}"]`])
  const name = (await row(page, id).locator('[data-row-name]').boundingBox())!
  await page.mouse.click(name.x + 5, name.y + name.height / 2) // the pointer itself: `click()` may scroll first
  await expect(row(page, id).locator('[data-one-line]')).toHaveCount(0)
  await settled(page)
  for (const [at] of await stop()) expect(Math.abs(at! - top), `${id}: ${at}, was ${top}`).toBeLessThanOrEqual(1)
}

test('a row clicked among the lines stays under the pointer, above the open one or below it', async ({ page }) => {
  await openWithTabs(page)
  await tab(page, 'shop-api').click()
  await settled(page)
  for (const id of ['docs', 'pm', 'docs']) await staysPut(page, id)
})

test('a row clicked at the very end of the list stays under the pointer too', async ({ page }) => {
  await openWithTabs(page)
  await tab(page, 'nightly-train').click()
  await settled(page)
  await list(page)
    .locator('.overflow-y-auto')
    .first()
    .evaluate((el) => (el.scrollTop = el.scrollHeight))
  for (const id of ['laptop~eval-report', 'nightly-train', 'laptop~eval-report']) await staysPut(page, id) // one of them below the open one
})

/** Clicks what `selector` finds with the mouse: in no frame does it leave its place. */
async function heldThere(page: Page, selector: string, opened: () => Promise<void>) {
  const box = (await page.locator(selector).boundingBox())!
  const stop = await watch(page, [selector])
  await page.mouse.click(box.x + 40, box.y + box.height / 2)
  await opened()
  await settled(page)
  for (const [at] of await stop()) expect(Math.abs(at! - box.y), `${selector}: ${at}, was ${box.y}`).toBeLessThanOrEqual(1)
}

test('a side chat clicked under a line stays under the pointer, the line above it drawn in full', async ({ page }) => {
  await openWithTabs(page, '&aside=release-post-fork')
  await tab(page, 'shop-api').click()
  await settled(page)
  const parent = row(page, 'release-notes')
  await parent.getByRole('button', { name: /^1 side chat/ }).click()
  await parent.scrollIntoViewIfNeeded()
  const chat = `[data-component="session list"] [data-row="demo/release-notes"] ul[aria-label="Side chats"] a`
  await heldThere(page, chat, async () => {
    await expect(page).toHaveURL(/\/s\/release-post-fork/)
    await expect(parent.locator('[data-one-line]')).toHaveCount(0)
  })
})

/** Pinned, hidden or archived as from another of the reader's devices. */
const mark = (page: Page, id: string, as: 'pin' | 'hide' | 'archive') =>
  page.evaluate(
    (path) =>
      fetch(`https://daemon.demo.invalid/v1/sessions/${path}`, {
        method: 'POST',
        headers: { Authorization: 'Bearer demo', 'Content-Type': 'application/json' },
        body: '{}',
      }),
    `${id}/${as}`,
  )

/** The chosen tab's session is in its group only while it is the open one: its mark keeps it out of there. */
async function guestChosen(page: Page, as: 'pin' | 'hide' | 'archive') {
  await mark(page, 'laptop~dotfiles', as)
  await tab(page, 'laptop~dotfiles').click()
  await settled(page)
  await expect(list(page).locator('[data-one-line]')).toHaveCount(0) // alone in its group
}

for (const [what, as] of [
  ['pinned', 'pin'],
  ['hidden', 'hide'],
  ['archived', 'archive'],
] as const)
  test(`a row clicked stays under the pointer when the chosen tab’s ${what} session leaves the group above it`, async ({ page }) => {
    await openWithTabs(page)
    await guestChosen(page, as)
    const [leaves, clicked] = [row(page, 'laptop~dotfiles'), row(page, 'tidy-up')]
    await clicked.scrollIntoViewIfNeeded()
    expect((await leaves.boundingBox())!.y).toBeLessThan((await clicked.boundingBox())!.y)
    await expect(clicked).toBeInViewport({ ratio: 1 })
    await heldThere(page, '[data-component="session list"] [data-row="demo/tidy-up"]', () => expect(page).toHaveURL(/\/s\/tidy-up/))
  })

test('a row clicked at the top of the list stays under the pointer when the chosen tab’s session goes back among the pinned', async ({
  page,
}) => {
  await openWithTabs(page)
  await guestChosen(page, 'pin')
  await list(page)
    .locator('.overflow-y-auto')
    .first()
    .evaluate((el) => (el.scrollTop = 0))
  await settled(page)
  const first = await list(page).locator('[data-row]').nth(1).getAttribute('data-row')
  await heldThere(page, `[data-component="session list"] [data-row="${first}"]`, () =>
    expect(page).toHaveURL(new RegExp(`/s/${first!.split('/')[1]}`)),
  )
})

test('the list goes to a chosen tab’s pinned session, which slides to its group meanwhile, and stays there', async ({ page }) => {
  await openWithTabs(page)
  await page.setViewportSize({ width: 1440, height: 520 })
  await guestChosen(page, 'pin')
  await expect(row(page, 'laptop~dotfiles')).toBeInViewport({ ratio: 1 }) // after its slide
  // Again from elsewhere, down among the others: the row slides up this time.
  await tab(page, 'web-app').click()
  await settled(page)
  await tab(page, 'laptop~dotfiles').click()
  await settled(page)
  await expect(row(page, 'laptop~dotfiles')).toBeInViewport({ ratio: 1 })
})

test('the list goes to a chosen tab’s pinned session far down a folded group, where its row stands after its slide', async ({ page }) => {
  await openWithTabs(page)
  await page.setViewportSize({ width: 1440, height: 420 })
  await mark(page, 'docs', 'pin')
  await tab(page, 'web-app').click()
  await settled(page)
  await list(page).locator('section[aria-label="acme/shop-api"] h3 [aria-expanded]').first().click()
  await settled(page)
  await tab(page, 'docs').click()
  await settled(page)
  await expect(row(page, 'docs')).toBeInViewport({ ratio: 1 })
  // Too far down for the group's head to show as well: the list went on to the row.
  const [head, body] = [group('acme/shop-api'), '[data-component="session list"] .overflow-y-auto'].map((s) => page.locator(s).first())
  expect((await head.boundingBox())!.y).toBeLessThan((await body.boundingBox())!.y - 20)
})

test('an archived session is in its project while its tab is the open one', async ({ page }) => {
  await openWithTabs(page)
  await expect(row(page, 'old-1')).toHaveCount(0)
  await tab(page, 'old-1').click()
  await expect(row(page, 'old-1')).toContainText('Archived')
  await expect(row(page, 'old-1')).toBeInViewport({ ratio: 1 })
  await tab(page, 'docs').click()
  await expect(row(page, 'old-1')).toHaveCount(0)
})
