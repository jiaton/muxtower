// The list goes with a chosen tab: what it showed put aside, the tab's project unfolded at the top, its rows as they are,
// all in one step (seen frame by frame), and a row clicked in it staying under the pointer.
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
  await list(page).getByRole('button', { name: 'Back to “page”' }).click()
  await expect(list(page).getByRole('searchbox')).toHaveValue('page')
  await expect(page).toHaveURL(/\/s\/shop-api/)
})

test('every row keeps its size and its three lines when a tab is chosen', async ({ page }) => {
  await openWithTabs(page)
  await settled(page)
  const rows = () =>
    list(page)
      .locator('[data-row]')
      .evaluateAll((all) =>
        all.map((el) => [
          el.getAttribute('data-row'),
          Math.round(el.getBoundingClientRect().height),
          el.querySelectorAll('[data-row-line]').length,
        ]),
      )
  const before = await rows()
  for (const id of ['shop-api', 'web-app']) {
    await tab(page, id).click()
    await expect(row(page, id).locator('[aria-current="page"]')).toBeVisible()
    await settled(page)
    expect(await rows()).toEqual(before)
  }
})

test('a session far down a project of ten or more comes wholly into view', async ({ page }) => {
  await openWithTabs(page, '&sessions=60')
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
    // The head at the top, or as far past it as the session's row needs, which then ends where the view does.
    const [head, at] = [seen.at(-1)![0]! - body!.y, (await row(page, id).boundingBox())!]
    if (id === 'shop-api') expect(head).toBeLessThan(-1)
    expect(Math.abs(id === 'shop-api' ? at.y + at.height - (body!.y + body!.height) : head)).toBeLessThanOrEqual(1)
    await expect(row(page, id)).toBeInViewport({ ratio: 1 })
  }
})

/** Clicks what `selector` finds with the mouse (or presses Enter on it): in no frame does it leave its place. */
async function heldThere(page: Page, selector: string, opened: () => Promise<void>, how: 'click' | 'Enter' = 'click') {
  const box = (await page.locator(selector).boundingBox())!
  const stop = await watch(page, [selector])
  if (how === 'click') await page.mouse.click(box.x + 40, box.y + box.height / 2)
  else await page.locator(`${selector} [data-row-link]`).press('Enter')
  await opened()
  await settled(page)
  for (const [at] of await stop()) expect(Math.abs(at! - box.y), `${selector}: ${at}, was ${box.y}`).toBeLessThanOrEqual(1)
}

const rowAt = (id: string) => `[data-component="session list"] [data-row="demo/${id}"]`
const opens = (page: Page, id: string) => () => expect(page).toHaveURL(new RegExp(`/s/${id}(\\?|$)`))

test('a row clicked in the chosen tab’s project stays under the pointer, above the open one or below it', async ({ page }) => {
  await openWithTabs(page)
  await tab(page, 'shop-api').click()
  await settled(page)
  for (const id of ['docs', 'pm', 'docs']) {
    await row(page, id).scrollIntoViewIfNeeded()
    await expect(row(page, id)).toBeInViewport({ ratio: 1 })
    await heldThere(page, rowAt(id), opens(page, id))
  }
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
async function guestChosen(page: Page, as: 'pin' | 'hide' | 'archive', id = 'laptop~dotfiles') {
  await mark(page, id, as)
  await tab(page, id).click()
  await settled(page)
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
    await heldThere(page, rowAt('tidy-up'), opens(page, 'tidy-up'))
  })

test('a row clicked at the very end of the list stays under the pointer when a session leaves the group above it', async ({ page }) => {
  await openWithTabs(page)
  await guestChosen(page, 'archive')
  await list(page)
    .locator('.overflow-y-auto')
    .first()
    .evaluate((el) => (el.scrollTop = el.scrollHeight))
  await settled(page)
  const last = (await list(page).locator('[data-row]').last().getAttribute('data-row'))!.split('/')[1]!
  await heldThere(page, rowAt(last), opens(page, last))
})

test('a side chat clicked stays under the pointer when the chosen tab’s session leaves a group above it', async ({ page }) => {
  await openWithTabs(page, '&aside=release-post-fork')
  await guestChosen(page, 'hide', 'web-app')
  const parent = row(page, 'release-notes')
  await parent.getByRole('button', { name: /^1 side chat/ }).click()
  await parent.evaluate((el) => el.scrollIntoView({ block: 'center' })) // room to scroll back by what leaves
  expect((await row(page, 'web-app').boundingBox())!.y).toBeLessThan((await parent.boundingBox())!.y)
  const chat = `${rowAt('release-notes')} ul[aria-label="Side chats"] a`
  await heldThere(page, chat, opens(page, 'release-post-fork'))
  await expect(page.locator(chat)).toHaveAttribute('aria-current', 'page')
  await expect(row(page, 'web-app')).toHaveCount(0)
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
  const id = first!.split('/')[1]!
  await heldThere(page, rowAt(id), opens(page, id))
})

const HOME = 'personal/dotfiles' // the project of `laptop~dotfiles`, far down the list
const at = (page: Page, name: string, id = 'laptop~dotfiles') => page.locator(`${group(name)} [data-row="demo/${id}"]`)

for (const how of ['click', 'Enter'] as const)
  test(`a pinned session opened from its row (${how}) stays there, though its tab was chosen before`, async ({ page }) => {
    await openWithTabs(page)
    await guestChosen(page, 'pin')
    await expect(at(page, HOME)).toBeVisible()
    await row(page, 'tidy-up').locator('[data-row-link]').click()
    await opens(page, 'tidy-up')()
    await expect(at(page, HOME)).toHaveCount(0) // back among the pinned
    await settled(page)
    await row(page, 'laptop~dotfiles').scrollIntoViewIfNeeded()
    await settled(page)
    await heldThere(page, rowAt('laptop~dotfiles'), opens(page, 'laptop~dotfiles'), how)
    await expect(at(page, HOME)).toHaveCount(0)
    // Its tab brings the list to its project as ever.
    for (const id of ['web-app', 'laptop~dotfiles']) {
      await tab(page, id).click()
      await settled(page)
    }
    await expect(at(page, HOME)).toBeInViewport({ ratio: 1 })
  })

test('a click on the chosen tab’s own row, open already, leaves it in its project', async ({ page }) => {
  await openWithTabs(page)
  await guestChosen(page, 'pin')
  await heldThere(page, rowAt('laptop~dotfiles'), opens(page, 'laptop~dotfiles'))
  await expect(at(page, HOME)).toBeInViewport({ ratio: 1 })
})

for (const [view, as] of [
  ['Hidden', 'hide'],
  ['Archived', 'archive'],
] as const)
  test(`a session opened from its row in the ${view} view stays there, though its tab was chosen before`, async ({ page }) => {
    await openWithTabs(page)
    await guestChosen(page, as)
    await tab(page, 'web-app').click()
    await settled(page)
    await page.getByRole('link', { name: new RegExp(`^${view}`) }).click()
    await expect(row(page, 'web-app')).toHaveCount(0)
    if (as === 'archive')
      await page
        .locator(`${group(HOME)} h3 [aria-expanded="false"]`)
        .first()
        .click() // its groups start folded
    await settled(page)
    await heldThere(page, rowAt('laptop~dotfiles'), opens(page, 'laptop~dotfiles'))
    await expect(list(page).getByRole('heading', { name: view, level: 1 })).toBeVisible()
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
