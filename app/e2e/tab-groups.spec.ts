// A chosen tab chooses the group of projects its session is in: the group's chip and the session's row both in view, in one
// step, with a mouse, a finger or a key.
import { expect, type Locator, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'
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

// The tab first, its list after the conversation: a finger comes down on the old list while the page is busy, and the
// browser takes the tap up only once the new one stands there. The CPU slowed, so that every tap falls into that time.
test('a tap on the old list, taken up on the new one, presses nothing there; the next tap does', async ({ browser }) => {
  test.setTimeout(90_000)
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  await openDemo(page, '?keep&sessions=60#/d/demo/s/nightly-train')
  await routeDrawn(tab(page, 'web-app'))
  await choose(page, 'web-app')
  const rows = list(page).locator('[data-row]')
  await page.evaluate(() => {
    const w = window as unknown as { pressed: string[] }
    w.pressed = []
    // What got through to the page, by the project it stands in.
    document.addEventListener('click', (e) => {
      const at = e.target instanceof Element && e.target.closest('[data-component="session list"]') ? e.target.closest('section') : null
      if (at) w.pressed.push(at.getAttribute('aria-label') ?? '')
    })
  })
  const cdp = await page.context().newCDPSession(page)
  const finger = (type: 'touchStart' | 'touchEnd', touchPoints: { x: number; y: number }[] = []) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
  let onNew = 0
  for (const what of ['[data-row-link]', '[data-folds]'])
    for (const [after, held] of [
      [40, 5],
      [120, 90],
      [200, 5],
    ] as const) {
      await tab(page, 'laptop~infra').tap()
      await expect(chosen(page)).toHaveText(/^Ops/)
      const old = await list(page)
        .locator('section')
        .evaluateAll((all) => all.map((e) => e.getAttribute('aria-label') ?? ''))
      await page.waitForTimeout(500)
      const [there, on] = [(await tab(page, 'web-app').boundingBox())!, (await list(page).locator(what).first().boundingBox())!]
      await page.evaluate(() => void ((window as unknown as { pressed: string[] }).pressed = []))
      // Not waited for: a busy page answers late, a finger does not ask.
      const sent = [finger('touchStart', [{ x: there.x + there.width / 2, y: there.y + there.height / 2 }]), finger('touchEnd')]
      await new Promise((r) => setTimeout(r, after))
      sent.push(finger('touchStart', [{ x: on.x + on.width / 2, y: on.y + on.height / 2 }]))
      await new Promise((r) => setTimeout(r, held))
      sent.push(finger('touchEnd'))
      await Promise.all(sent)
      await expect(chosen(page)).toHaveText(/^Product/)
      await page.waitForTimeout(400)
      const pressed = await page.evaluate(() => (window as unknown as { pressed: string[] }).pressed)
      onNew += pressed.filter((project) => !old.includes(project)).length
    }
  expect(onNew).toBe(0)
  await rows.first().locator('[data-row-link]').first().tap()
  await expect(rows.first().locator('a[aria-current="page"]')).toHaveCount(1)
})

test('the old list scrolled while the new one is awaited: the new one still comes with the session in view', async ({ browser }) => {
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  await openDemo(page, '?keep&sessions=60#/d/demo/s/nightly-train')
  await routeDrawn(tab(page, 'web-app'))
  await choose(page, 'web-app')
  await settled(page)
  // The wheel turned over the old list as soon as the other session is the open one: before its list has come.
  await page.evaluate(() => {
    const watch = new MutationObserver(() => {
      if (!document.querySelector('[data-tab-id="demo/docs-site"] [aria-current="page"]')) return
      watch.disconnect()
      const chip = document.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent ?? 'none'
      document.querySelector('[data-component="session list"] [data-row]')!.dispatchEvent(new WheelEvent('wheel', { bubbles: true }))
      document.documentElement.dataset.turnedOver = chip
    })
    watch.observe(document.body, { subtree: true, attributes: true, childList: true })
  })
  await tab(page, 'docs-site').tap()
  await expect(chosen(page)).toHaveCount(0)
  await settled(page)
  expect(await page.evaluate(() => document.documentElement.dataset.turnedOver)).toMatch(/^Product/)
  await expect(row(page, 'docs-site')).toBeInViewport({ ratio: 1 })
})

// Drawn in pieces, the new list is begun anew by whatever else changes: here a session's name, twenty times a second, on a
// page four times slower. When it is drawn in one go instead is held by clocks of their own, in `src/routes/-tab-groups.test.tsx`
// and `use-list-after.test.tsx`: here most of the time is the dev server's own work.
test('sessions changing all the time: the new list still comes, in one step, never half', async ({ browser }) => {
  test.setTimeout(60_000)
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  await openDemo(page, '?keep&sessions=60#/d/demo/s/nightly-train')
  await routeDrawn(tab(page, 'web-app'))
  await choose(page, 'web-app')
  await choose(page, 'laptop~infra')
  await list(page).getByRole('searchbox', { name: 'Search sessions' }).fill('infra') // put aside for the tab: the field empties
  await expect(page).toHaveURL(/q=infra/)
  await settled(page)
  await expect(back(page)).toHaveCount(0)
  await (await page.context().newCDPSession(page)).send('Emulation.setCPUThrottlingRate', { rate: 4 })
  await page.evaluate(() => {
    const w = window as unknown as { shown: string[]; answered: number; atPress: number; atNew?: number }
    const headers = { Authorization: 'Bearer demo', 'Content-Type': 'application/json' }
    let n = 0
    w.answered = 0
    setInterval(
      () =>
        void fetch('https://daemon.demo.invalid/v1/sessions/shop-api', {
          method: 'PATCH',
          headers,
          body: JSON.stringify({ name: `shop-api ${n++}` }),
        }).then((answer) => answer.ok && w.answered++),
      50,
    )
    w.shown = []
    addEventListener(
      'click',
      () => {
        w.atPress = w.answered
        const look = () => {
          const list = document.querySelector('[data-component="session list"]')!
          const chip = list.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent
          const now = `${chip}: ${list.querySelectorAll('[data-row]').length} rows, ${list.querySelector('[data-row]:has([aria-current="page"])')?.getAttribute('data-row')}, “${list.querySelector<HTMLInputElement>('input[type="search"]')?.value}”, ${list.querySelector('[data-component="list aside"]')?.textContent ?? 'no way back'}`
          if (w.shown.at(-1) !== now) w.shown.push(now)
          if (chip?.startsWith('Product')) w.atNew ??= w.answered
          requestAnimationFrame(look)
        }
        look()
      },
      { once: true, capture: true },
    )
  })
  await tab(page, 'web-app').tap()
  await expect(chosen(page)).toHaveText(/^Product/, { timeout: 20_000 }) // a stop for a page that hangs, not a measure
  await settled(page)
  const { shown, atPress, atNew } = await page.evaluate(() => {
    const { shown, atPress, atNew } = window as unknown as { shown: string[]; atPress: number; atNew: number }
    return { shown, atPress, atNew }
  })
  expect(shown).toHaveLength(2)
  expect(shown[0]).toMatch(/^Ops.*demo\/laptop~infra, “infra”, no way back$/)
  expect(shown[1]).toMatch(/^Product.*demo\/web-app, “”, Back to .*“infra”/)
  expect(atNew).toBeGreaterThan(atPress) // sessions did change while it was on its way
})

// Each with a start of its own: slowed so, all four in one page use up the time a test has.
for (const what of ['another tab', 'Back', 'a chip', 'a search'] as const)
  test(`what is done while the new list is drawn wins: ${what}; the list before it never flashes`, async ({ browser }) => {
    test.setTimeout(120_000)
    // Slowed four times, beside other tests, the list's drawing alone can take over three seconds, and begins one to three after
    // the press. This test is about the order; that it is not put off for longer than a second is held by
    // `src/routes/-tab-groups.test.tsx` and `use-list-after.test.tsx`.
    const slow = { timeout: 10_000 }
    const page = await (await browser.newContext(UNFOLDED)).newPage()
    await keepPins(page)
    // How many lists there were when the page heard of what is done: counted there and then, before the app hears of it (its own
    // listeners are set later), with what was changed until then told first.
    await page.addInitScript(() => {
      const w = window as unknown as { seen?: string[]; had: number; told?: () => void; times?: string[] }
      const heard = (e: Event) => {
        w.told?.()
        w.had = w.seen?.length ?? 0
        w.times?.push(`${Math.round(performance.now())} ${e.type}`)
      }
      for (const type of ['click', 'popstate', 'input']) addEventListener(type, heard, true)
    })
    await openDemo(page, '?keep&sessions=60#/d/demo/s/nightly-train')
    await routeDrawn(tab(page, 'web-app'))
    await choose(page, 'web-app')
    await (await page.context().newCDPSession(page)).send('Emulation.setCPUThrottlingRate', { rate: 4 })
    const field = list(page).getByRole('searchbox', { name: 'Search sessions' })
    const chip = (name: RegExp) => chips(page).getByRole('link', { name })
    const [act, end] = (
      {
        'another tab': [() => tab(page, 'docs-site').dispatchEvent('click'), 'docs-site All'],
        Back: [() => page.evaluate(() => history.back()), 'laptop~infra Ops'],
        'a chip': [() => chip(/^PMs/).dispatchEvent('click'), '* PMs'],
        'a search': [() => field.fill('web'), 'web-app Product web'],
      } satisfies Record<typeof what, [() => Promise<unknown>, string]>
    )[what]
    // By the last its drawing has begun, and is put off for what is done: slowed so, that is where it could come up after all.
    for (const after of what === 'another tab' || what === 'Back' ? [120, 260, 400] : [120, 260]) {
      await tab(page, 'laptop~infra').tap()
      await expect(chosen(page)).toHaveText(/^Ops/, slow)
      await field.fill('')
      await settled(page)
      await page.evaluate(() => {
        const w = window as unknown as { seen: string[]; told: () => void; times: string[]; watch?: MutationObserver }
        w.seen = []
        w.times = []
        w.watch?.disconnect()
        const look = () => {
          const chosen = document.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent ?? 'All'
          const typed = document.querySelector<HTMLInputElement>('[data-component="session list"] input[type="search"]')?.value ?? ''
          const now = `${chosen.replace(/\d+$/, '')} ${typed}`.trim()
          if (w.seen.at(-1) === now) return
          w.seen.push(now)
          w.times.push(`${Math.round(performance.now())} shows ${now}`)
        }
        w.watch = new MutationObserver(look)
        w.told = () => void (w.watch!.takeRecords().length && look())
        w.watch.observe(document.body, { subtree: true, childList: true, attributes: true })
      })
      const stood = await chip(/^PMs/).boundingBox()
      await tab(page, 'web-app').dispatchEvent('click')
      await page.waitForTimeout(after)
      await page.evaluate(() => 0) // answered between two pieces of the drawing: so what is done falls into it, not before it
      await act()
      const [id, ...shows] = end.split(' ')
      const now = () => page.evaluate(() => (window as unknown as { seen: string[] }).seen)
      await expect
        .poll(async () => (await now()).at(-1), { message: `${what} after ${after} ms`, ...slow })
        .toBe(shows.join(' '))
        .catch(async (e: Error) => {
          const { had, seen, times } = await page.evaluate(() => window as unknown as { had: number; seen: string[]; times: string[] })
          throw new Error(`${e.message}\n${had} shown when it was done, of: ${seen.join(', ')}\nat (ms): ${times.join(', ')}`)
        })
      await settled(page)
      const seen = await now()
      expect(seen.at(-1), `${what} after ${after} ms`).toBe(shows.join(' '))
      // From then on straight to it: the tab's own list only if it was there already, or is what shows now. Known, and allowed:
      // a list that came just before, in a page too busy to paint it, is painted after what was done; the right one follows it.
      // A list half drawn when the next tab is chosen, and then finished all the same, is a race: caught here often, not always.
      // `use-list-after.test.tsx` has it each time ("another tab while the list of the one before is being drawn").
      const had = await page.evaluate(() => (window as unknown as { had: number }).had)
      if (what !== 'a search')
        expect(seen.slice(Math.max(1, had)).filter((s) => s === 'Product').length, `${what} after ${after} ms: ${seen.join(', ')}`).toBe(0)
      // Pressed at once, also where the new list came just before: this chip is what it was, and its press counts.
      if (what === 'a chip') expect(await chip(/^PMs/).boundingBox(), `${what} after ${after} ms`).toEqual(stood)
      if (id !== '*') await expect(page).toHaveURL(new RegExp(`/s/${id}`))
      if (id !== '*' && what !== 'a search') await expect(row(page, id!).locator('[aria-current="page"]')).toBeVisible()
    }
  })

test('a row of the old list tapped while the new one is drawn opens its own session, or nothing; never another', async ({ browser }) => {
  test.setTimeout(90_000)
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  await openDemo(page, '?keep&sessions=60#/d/demo/s/nightly-train')
  await routeDrawn(tab(page, 'web-app'))
  await choose(page, 'web-app')
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
  const finger = (type: 'touchStart' | 'touchEnd', touchPoints: { x: number; y: number }[] = []) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
  for (const after of [120, 260, 120, 260, 180, 340]) {
    await tab(page, 'laptop~infra').tap()
    await expect(chosen(page)).toHaveText(/^Ops/)
    await settled(page)
    const other = list(page).locator('[data-row]:not(:has([aria-current="page"]))').first()
    const id = (await other.getAttribute('data-row'))!.replace('demo/', '')
    const [there, on] = [(await tab(page, 'web-app').boundingBox())!, (await other.locator('[data-row-link]').boundingBox())!]
    await page.evaluate(() => {
      const w = window as unknown as { ids: string[]; look?: MutationObserver }
      w.ids = []
      w.look?.disconnect()
      w.look = new MutationObserver(() => {
        const at = /\/s\/([^?]+)/.exec(location.hash)?.[1] ?? ''
        if (w.ids.at(-1) !== at) w.ids.push(at)
      })
      w.look.observe(document.body, { subtree: true, childList: true, attributes: true })
    })
    const sent = [finger('touchStart', [{ x: there.x + there.width / 2, y: there.y + there.height / 2 }]), finger('touchEnd')]
    await new Promise((r) => setTimeout(r, after))
    sent.push(finger('touchStart', [{ x: on.x + on.width / 2, y: on.y + on.height / 2 }]))
    await new Promise((r) => setTimeout(r, 40))
    sent.push(finger('touchEnd'))
    await Promise.all(sent)
    await expect(chosen(page)).toHaveText(/^Product/)
    await settled(page)
    await settled(page)
    const ids = await page.evaluate(() => (window as unknown as { ids: string[] }).ids)
    expect(['web-app', id], `after ${after} ms: ${ids.join(', ')}`).toContain(ids.at(-1))
    expect(
      ids.filter((x) => !['laptop~infra', 'web-app', id].includes(x)),
      `after ${after} ms`,
    ).toEqual([])
  }
})

test('a press in the moment between the new list and its paint: a chip that is what it was counts; one that moved, or is chosen or let go by it, and a row do nothing', async ({
  browser,
}) => {
  test.setTimeout(90_000)
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  await keepPins(page)
  // By the page's clock, which stands still: one frame after the tab its conversation counts as drawn, and the list comes; that
  // the list is painted it hears a frame later, which comes only once the clock goes on. So just one frame must pass: counted.
  const frames = () => page.evaluate(() => (window as unknown as { framesSeen: number }).framesSeen)
  await page.clock.install()
  await openDemo(page, '?keep&sessions=60#/d/demo/s/laptop~infra')
  await routeDrawn(tab(page, 'web-app'))
  const cdp = await page.context().newCDPSession(page)
  const finger = (type: 'touchStart' | 'touchEnd', touchPoints: { x: number; y: number }[] = []) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
  const middle = async (on: Locator) => {
    const { x, y, width, height } = (await on.boundingBox())!
    return { x: x + width / 2, y: y + height / 2 }
  }
  const chip = (name: RegExp) => chips(page).getByRole('link', { name })
  const scroller = chips(page).locator('[data-scroll-row]')
  const tapped = async (on: Locator) => {
    const at = await middle(on)
    expect(await on.evaluate((el, { x, y }) => el.contains(document.elementFromPoint(x, y)), at)).toBe(true) // not cut off there
    await page.touchscreen.tap(at.x, at.y)
  }
  const another = list(page).locator('[data-row]:not(:has([aria-current="page"])) [data-row-link]').first()
  const cases: [string, () => Promise<unknown>, RegExp, { before?: () => Promise<unknown>; down?: Locator }?][] = [
    ['a chip that is what it was', () => tapped(chip(/^PMs/)), /^PMs/],
    ['its click alone', () => chip(/^PMs/).dispatchEvent('click'), /^PMs/],
    ['a finger on it since before the change', () => finger('touchEnd'), /^PMs/, { down: chip(/^PMs/) }],
    ['the chip just chosen', () => tapped(chip(/^Product/)), /^Product/],
    ['the chip just let go', () => tapped(chip(/^Ops/)), /^Product/],
    ['a row', () => tapped(another), /^Product/],
    // Last, as the row stays this narrow: the chosen chip is half out of view, and is scrolled into it.
    [
      'a chip that moved',
      () => tapped(chip(/^PMs/)),
      /^Product/,
      {
        before: async () => {
          await page.addStyleTag({ content: 'nav[aria-label="Projects"] { width: 250px }' })
          await scroller.evaluate((el) => (el.scrollLeft = el.scrollWidth))
        },
      },
    ],
  ]
  for (const [what, press, end, { before, down } = {}] of cases)
    await test.step(what, async () => {
      await tab(page, 'laptop~infra').tap()
      await expect(chosen(page)).toHaveText(/^Ops/)
      await before?.()
      await settled(page)
      await page.clock.pauseAt(await page.evaluate(() => Date.now() + 100))
      await page.evaluate(() => {
        const w = window as unknown as { framesSeen: number }
        const count = () => void (w.framesSeen++, requestAnimationFrame(count))
        if (w.framesSeen === undefined) requestAnimationFrame(count)
        w.framesSeen = 0
      })
      while (!(await frames())) await page.clock.runFor(1)
      const left = await scroller.evaluate((el) => el.scrollLeft)
      const stood = await chip(/^PMs/).boundingBox()
      await tab(page, 'web-app').dispatchEvent('click')
      await expect(page).toHaveURL(/\/s\/web-app/)
      await expect(page.getByRole('log', { name: 'Conversation' })).toContainText('billing')
      await expect(chosen(page)).toHaveText(/^Ops/)
      if (down) await finger('touchStart', [await middle(down)])
      await page.clock.runFor(20) // 16 to a frame
      await expect(chosen(page)).toHaveText(/^Product/)
      if (before) expect(await scroller.evaluate((el) => el.scrollLeft)).not.toBe(left)
      else expect(await chip(/^PMs/).boundingBox()).toEqual(stood)
      expect(await frames()).toBe(2)
      await press()
      await page.evaluate(() => 0)
      await page.clock.resume()
      await settled(page)
      await expect(chosen(page)).toHaveText(end)
      if (String(end) === String(/^Product/)) await expect(page).toHaveURL(/\/s\/web-app/)
    })
})
