// The pinned sessions as tabs, on wide screens: pin, open, put in order, unpin, a reload, Back, the switch in Settings,
// their room by device, their sizes, and a first load that moves nothing.
import { expect, test, type Locator, type Page } from '@playwright/test'
import { demoReady, openDemo, routeDrawn } from './demo'

const DESKTOP = { viewport: { width: 1440, height: 900 } }
const tabBar = (page: Page) => page.getByRole('navigation', { name: 'Pinned sessions' })
const tab = (page: Page, id: string) => tabBar(page).locator(`[data-tab-id="demo/${id}"]`)
const tabIds = (page: Page) =>
  tabBar(page)
    .locator('[data-tab-id]')
    .evaluateAll((els) => els.map((el) => el.getAttribute('data-tab-id')!.replace('demo/', '')))
const list = (page: Page) => page.locator('[data-component="session list"]')
const row = (page: Page, id: string) => list(page).locator(`[data-row="demo/${id}"]`)
const pinnedGroup = (page: Page) => list(page).locator('section[aria-label="Pinned"]')
const header = (page: Page) => page.locator('[data-component="session header"]')

/** As `?pins` has them, in the order of a first visit. */
const SEVEN = ['laptop~web-pm', 'web-app', 'pm', 'lead', 'bill-lead', 'laptop~mobile-push', 'nightly-train']

/** Pins these before the demo opens, as `?keep` finds them (once: a reload keeps what was changed since). */
const pin = (page: Page, ids: string[]) =>
  page.addInitScript((all) => {
    const key = 'muxtower-demo:muxtower.demo-pins'
    if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(Object.fromEntries(all.map((id) => [id, true]))))
  }, ids)

async function chooseInMenu(page: Page, id: string, item: RegExp) {
  await row(page, id).locator('[data-row-link]').first().click({ button: 'right' })
  await page.getByRole('menuitem', { name: item }).click()
}

/** A tab is lifted by a key, and its next key is heard: dnd-kit says the first a timer's turn before it listens for more. */
async function pickedUp(page: Page, said: RegExp) {
  await expect(page.getByText(said)).toBeAttached()
  await page.evaluate(() => new Promise((heard) => requestAnimationFrame(() => setTimeout(heard, 50))))
}

test('a pin adds a tab at the end and × takes it away, the session untouched; a click on any other session adds none', async ({
  browser,
}) => {
  const page = await openDemo(browser, '?keep#/d/demo/s/docs', DESKTOP)
  await routeDrawn(header(page))
  await expect(tabBar(page)).toHaveCount(0) // nothing pinned: no bar
  await chooseInMenu(page, 'web-app', /^Pin/)
  await expect.poll(() => tabIds(page)).toEqual(['web-app'])
  await chooseInMenu(page, 'pm', /^Pin/)
  await chooseInMenu(page, 'shop-api', /^Pin/)
  const three = ['web-app', 'pm', 'shop-api']
  await expect.poll(() => tabIds(page)).toEqual(three)
  await expect(pinnedGroup(page)).toHaveCount(0)
  await expect(tabBar(page).locator('[data-tab-active]')).toHaveCount(0) // the open one is not pinned

  await row(page, 'lead').locator('[data-row-link]').first().click()
  await expect(page).toHaveURL(/\/s\/lead/)
  expect(await tabIds(page)).toEqual(three)
  await expect(tabBar(page).locator('[data-tab-active]')).toHaveCount(0)
  await row(page, 'pm').locator('[data-row-link]').first().click()
  await expect(tab(page, 'pm')).toHaveAttribute('data-tab-active', 'true')
  // The strip and its other tabs have the title bar's ground, the open one another.
  await page.mouse.move(900, 600) // off the tabs: under the mouse one has a ground of its own
  const ground = (of: Locator) => of.evaluate((el) => getComputedStyle(el).backgroundColor)
  const bar = await ground(header(page))
  expect([await ground(tabBar(page)), await ground(tab(page, 'web-app')), await ground(tab(page, 'shop-api'))]).toEqual([bar, bar, bar])
  expect(await ground(tab(page, 'pm'))).not.toBe(bar)

  await tab(page, 'pm').getByRole('button', { name: 'Unpin Plan 2.5' }).click()
  await expect.poll(() => tabIds(page)).toEqual(['web-app', 'shop-api'])
  await expect(page).toHaveURL(/\/s\/pm/)
  await expect(header(page)).toContainText('Plan 2.5')
  await chooseInMenu(page, 'pm', /^Pin/)
  await expect.poll(() => tabIds(page)).toEqual(['web-app', 'shop-api', 'pm'])
  await page.context().close()
})

test('a tab dragged onto the one before it stays there after a reload', async ({ page }) => {
  await page.setViewportSize(DESKTOP.viewport)
  await pin(page, ['web-app', 'pm', 'shop-api'])
  await openDemo(page, '?keep#/d/demo/s/docs')
  const first = ['web-app', 'pm', 'shop-api']
  await expect.poll(() => tabIds(page)).toEqual(first)
  const from = (await tab(page, 'pm').boundingBox())!
  const to = (await tab(page, 'web-app').boundingBox())!
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2)
  await page.mouse.down()
  await page.mouse.move(from.x + from.width / 2 - 12, from.y + from.height / 2, { steps: 3 })
  await page.mouse.move(to.x + to.width / 4, to.y + to.height / 2, { steps: 10 })
  await page.mouse.up()
  const moved = ['pm', 'web-app', 'shop-api']
  await expect.poll(() => tabIds(page)).toEqual(moved)
  await expect(page.locator('.cursor-grabbing')).toHaveCount(0)
  await page.reload()
  await demoReady(page)
  await expect.poll(() => tabIds(page)).toEqual(moved)
})

test('switched off in Settings the list has its Pinned group again, and there is no tab', async ({ browser }) => {
  const page = await openDemo(browser, '?pins#/d/demo/s/docs', DESKTOP)
  await expect.poll(() => tabIds(page)).toEqual(SEVEN)
  await page.getByRole('link', { name: /^Settings/ }).click()
  await page.getByRole('link', { name: /^Sessions/ }).click()
  const toggle = page.getByRole('switch', { name: 'Pinned sessions as tabs' })
  await routeDrawn(toggle)
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-checked', 'false')
  await page.getByRole('link', { name: /^All/ }).click()
  await expect(pinnedGroup(page).locator('[data-row]')).toHaveCount(SEVEN.length)
  await expect(tabBar(page)).toHaveCount(0)
  await page.context().close()
})

for (const [name, viewport, shown] of [
  ['a phone upright', { width: 390, height: 844 }, true], // in the list (`phone-strip.spec.ts`)
  ['a phone sideways', { width: 932, height: 430 }, false],
  ['a tablet upright', { width: 820, height: 1180 }, true],
  ['a tablet sideways', { width: 1180, height: 820 }, true],
] as const) {
  test(`${name}: ${shown ? 'tabs, and no Pinned group' : 'the Pinned group, and no tabs'}`, async ({ browser }) => {
    const page = await openDemo(browser, '?pins#/', { viewport, hasTouch: true, isMobile: true })
    await expect(row(page, 'web-app')).toHaveCount(1)
    await expect(tabBar(page)).toHaveCount(shown ? 1 : 0)
    await expect(pinnedGroup(page)).toHaveCount(shown ? 0 : 1)
    await page.context().close()
  })
}

test('a tab’s address is its session’s own, the same whatever is open or filtered, and opens it elsewhere', async ({ browser }) => {
  const page = await openDemo(browser, '?pins#/d/demo/s/docs?view=working', DESKTOP)
  const hrefs = () =>
    tabBar(page)
      .locator('a')
      .evaluateAll((all) => all.map((a) => (a as HTMLAnchorElement).href))
  const before = await hrefs()
  expect(before.map((href) => href.split('/s/')[1])).toEqual(SEVEN)
  await tab(page, 'web-app').getByRole('link').click()
  await expect(page).toHaveURL(/\/s\/web-app/)
  await expect(tab(page, 'web-app').getByRole('link')).toHaveAttribute('aria-current', 'page')
  await expect(tabBar(page).locator('[aria-current]')).toHaveCount(1)
  expect(await hrefs()).toEqual(before)
  const other = await page.context().newPage()
  await other.goto(before[SEVEN.indexOf('pm')]!)
  await demoReady(other)
  await expect(other.locator('[data-component="session header"] h1')).toHaveText('PM')
  await page.context().close()
})

test('a tab moved by keys stays where they put it, though the mouse was nudged elsewhere', async ({ browser }) => {
  const page = await openDemo(browser, '?pins#/d/demo/s/docs', DESKTOP)
  await tab(page, 'web-app').getByRole('link').focus()
  await page.keyboard.press('Space')
  await pickedUp(page, /^Picked up web-app, tab 2 of 7/)
  await page.keyboard.press('ArrowLeft')
  await expect(page.getByText('Moved to place 1 of 7.')).toBeAttached()
  await page.mouse.move(900, 600)
  await page.mouse.move(910, 610)
  await page.keyboard.press('Space')
  await expect(page.getByText('Put at place 1 of 7.')).toBeAttached()
  expect((await tabIds(page))[0]).toBe('web-app')
  await page.context().close()
})

test('Ctrl/Cmd+click and a middle click on a tab are the browser’s own, and unpin nothing', async ({ browser }) => {
  const page = await openDemo(browser, '?pins#/d/demo/s/docs', DESKTOP)
  const link = tab(page, 'web-app').getByRole('link')
  await routeDrawn(link)
  // Asked of the click itself, not of the page it opens: that one does open, but Playwright's list of pages now and then
  // misses it in the headless browser.
  await page.evaluate(() => {
    for (const type of ['click', 'auxclick'])
      addEventListener(type, (e) => {
        const href = (e.target as Element).closest('a')?.getAttribute('href')
        document.documentElement.dataset.clicked = `${type} ${href} ${e.defaultPrevented ? 'taken' : 'left alone'}`
      })
  })
  for (const [how, type] of [
    [{ modifiers: ['ControlOrMeta'] }, 'click'],
    [{ button: 'middle' }, 'auxclick'],
  ] as const) {
    await link.click(how as Parameters<typeof link.click>[0])
    await expect(page.locator('html')).toHaveAttribute('data-clicked', new RegExp(`^${type} .*/s/web-app.* left alone$`))
    await page.bringToFront()
  }
  await expect(page).toHaveURL(/\/s\/docs/)
  expect(await tabIds(page)).toEqual(SEVEN)
  await page.context().close()
})

test('two windows of one browser keep one order', async ({ browser }) => {
  const one = await openDemo(browser, '?keep&pins#/d/demo/s/docs', DESKTOP)
  await expect.poll(() => tabIds(one)).toEqual(SEVEN)
  const two = await openDemo(await one.context().newPage(), '?keep&pins#/d/demo/s/docs')
  await expect.poll(() => tabIds(two)).toEqual(SEVEN)
  await tab(two, 'web-app').getByRole('link').focus()
  await two.keyboard.press('Space')
  await pickedUp(two, /^Picked up web-app, tab 2 of 7/)
  await two.keyboard.press('ArrowLeft')
  await expect(two.getByText('Moved to place 1 of 7.')).toBeAttached()
  await two.keyboard.press('Space')
  const moved = ['web-app', 'laptop~web-pm', ...SEVEN.slice(2)]
  await expect.poll(() => tabIds(two)).toEqual(moved)
  await expect.poll(() => tabIds(one)).toEqual(moved)
  await one.context().close()
})

/** Counts what each page writes of the tabs' order. */
const countWrites = (page: Page) =>
  page.addInitScript(() => {
    const write = Storage.prototype.setItem
    Object.assign(window, { writes: 0 })
    Storage.prototype.setItem = function (key: string, value: string) {
      if (key.endsWith('muxtower.session-tabs')) (window as unknown as { writes: number }).writes++
      write.call(this, key, value)
    }
  })
const writes = (page: Page) => page.evaluate(() => (window as unknown as { writes: number }).writes)

test('two windows whose lists disagree about a pin: one write for it, and a move made meanwhile stays', async ({ browser }) => {
  // Each window of the demo has a hub of its own: the second never hears of the first's pin, as with its stream down.
  const one = await (await browser.newContext(DESKTOP)).newPage()
  const two = await one.context().newPage()
  for (const page of [one, two]) {
    await countWrites(page)
    await openDemo(page, '?keep&pins#/d/demo/s/docs')
    await expect.poll(() => tabIds(page)).toEqual(SEVEN)
  }
  const before = [await writes(one), await writes(two)]
  const since = async () => [(await writes(one)) - before[0]!, (await writes(two)) - before[1]!]
  await one.bringToFront()
  await chooseInMenu(one, 'shop-api', /^Pin/)
  await expect.poll(() => tabIds(one)).toEqual([...SEVEN, 'shop-api'])
  await one.waitForTimeout(500) // time for the windows to answer each other
  expect(await since()).toEqual([1, 0])
  expect(await tabIds(two)).toEqual(SEVEN)

  await tab(one, 'shop-api').getByRole('link').focus()
  await one.keyboard.press('Space')
  await pickedUp(one, /^Picked up shop-api, tab 8 of 8/)
  await one.keyboard.press('ArrowLeft')
  await expect(one.getByText('Moved to place 7 of 8.')).toBeAttached()
  await one.keyboard.press('Space')
  const moved = [...SEVEN.slice(0, 6), 'shop-api', 'nightly-train']
  await expect.poll(() => tabIds(one)).toEqual(moved)
  await two.bringToFront()
  await chooseInMenu(two, 'shop-api', /^Pin/) // now it hears of the pin too
  await expect.poll(() => tabIds(two)).toEqual(moved)
  await two.waitForTimeout(500)
  expect(await tabIds(one)).toEqual(moved)
  expect(await since()).toEqual([2, 0])
  await one.context().close()
})

test('Back, Forward and a reload go by the session’s own address, and bring its row into view', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 700 })
  await pin(page, ['web-app', 'laptop~dotfiles'])
  await openDemo(page, '?keep&sessions=60#/')
  const at = async (id: string, pinned: boolean) => {
    await expect(page).toHaveURL(new RegExp(`/s/${id}(\\?|$)`))
    await routeDrawn(row(page, id).locator('[aria-current="page"]'))
    await expect(row(page, id)).toBeInViewport({ ratio: 1 })
    await expect(tabBar(page).locator('[data-tab-active]')).toHaveCount(pinned ? 1 : 0)
    await expect.poll(async () => (await tabIds(page)).sort()).toEqual(['laptop~dotfiles', 'web-app'])
  }
  const reloaded = async (id: string, pinned: boolean) => {
    await page.reload()
    await demoReady(page)
    await at(id, pinned)
  }
  await tab(page, 'laptop~dotfiles').getByRole('link').click() // far down the list
  await at('laptop~dotfiles', true)
  await reloaded('laptop~dotfiles', true)
  await row(page, 'docs').locator('[data-row-link]').first().click()
  await at('docs', false)
  await reloaded('docs', false)
  await tab(page, 'web-app').getByRole('link').click()
  await at('web-app', true)
  await reloaded('web-app', true)
  await page.goBack()
  await at('docs', false)
  await page.goBack()
  await at('laptop~dotfiles', true)
  await page.goForward()
  await at('docs', false)
})

test('a reload with a slow answer: the bar’s room is held, and neither the Pinned group nor a jump shows', async ({ page }) => {
  await page.setViewportSize(DESKTOP.viewport)
  await openDemo(page, '?keep&pins&latency=700#/d/demo/s/pm')
  await expect.poll(() => tabIds(page)).toEqual(SEVEN)
  await expect.poll(() => page.evaluate(() => localStorage.getItem('muxtower.session-tabs'))).toContain('nightly-train')
  await page.addInitScript(() => {
    const seen: string[] = []
    Object.assign(window, { seen })
    const look = () => {
      const top = (s: string) => document.querySelector(s)?.getBoundingClientRect().top
      const pane = top('[data-component="session header"]')
      const state = JSON.stringify({
        room: document.querySelector('[data-component^="session tabs"]')?.getBoundingClientRect().height,
        pane,
        pinned: Boolean(document.querySelector('section[aria-label="Pinned"]')),
      })
      if (seen.at(-1) !== state) seen.push(state)
      requestAnimationFrame(look)
    }
    requestAnimationFrame(look)
  })
  await page.reload()
  await demoReady(page)
  await expect.poll(() => tabIds(page)).toEqual(SEVEN)
  await routeDrawn(header(page))
  const seen = (await page.evaluate(() => (window as unknown as { seen: string[] }).seen)).map(
    (s) => JSON.parse(s) as { room?: number; pane?: number; pinned: boolean },
  )
  const drawn = seen.filter((s) => s.room !== undefined || s.pane !== undefined)
  expect(new Set(drawn.map((s) => s.room)), JSON.stringify(seen)).toEqual(new Set([37]))
  expect(new Set(drawn.flatMap((s) => s.pane ?? [])).size, JSON.stringify(seen)).toBe(1)
  expect(seen.some((s) => s.pinned)).toBe(false)
})

test('ten tabs scroll sideways, each wide enough for its words, the open one in view and clear of its ×', async ({ page }) => {
  await page.setViewportSize({ width: 1180, height: 820 })
  const more = ['shop-api', 'docs', 'plan-launch', 'laptop~infra', 'ds-tokens', 'laptop~dotfiles']
  await pin(page, ['nightly-train', 'web-app', 'laptop~web-pm', 'bill-lead', ...more])
  await openDemo(page, '?keep#/d/demo/s/plan-launch')
  await expect.poll(async () => (await tabIds(page)).length).toBe(10)
  const measured = () =>
    tabBar(page).evaluate((nav) => {
      const bar = nav.querySelector('[data-scroll-row]')!.getBoundingClientRect()
      const tabs = [...nav.querySelectorAll('[data-tab-id]')].map((el) => ({
        width: el.getBoundingClientRect().width,
        // Its name, and its project where the name is another tab's too.
        words: [...el.querySelectorAll('.truncate')].map((part) => {
          const range = document.createRange()
          range.selectNodeContents(part)
          return { room: part.getBoundingClientRect().width, words: range.getBoundingClientRect().width }
        }),
      }))
      const open = nav.querySelector('[data-tab-active]')!
      const at = open.getBoundingClientRect()
      return {
        tabs,
        inView: at.left >= bar.left - 1 && at.right <= bar.right + 1,
        clear: open.querySelector('button')!.getBoundingClientRect().left - open.querySelector('.truncate')!.getBoundingClientRect().right,
      }
    })
  await expect.poll(async () => (await measured()).inView).toBe(true)
  const { tabs, clear } = await measured()
  for (const { width, words } of tabs) {
    expect(width).toBeGreaterThanOrEqual(112)
    for (const part of words) expect(part.room).toBeGreaterThanOrEqual(Math.min(60, part.words) - 1)
  }
  expect(clear).toBeGreaterThanOrEqual(0)
  for (const id of [(await tabIds(page)).at(-1)!, (await tabIds(page))[0]!]) {
    await tab(page, id).getByRole('link').click()
    await expect(tab(page, id)).toHaveAttribute('data-tab-active', 'true')
    await expect.poll(async () => (await measured()).inView).toBe(true)
  }
})
