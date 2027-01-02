// The session tabs on a touch screen: which sizes have them, and a foldable folded and unfolded with a session open. The
// same page all along: the session, its draft and places kept, its terminal asked for once; tabs, the list's own strip of
// them (one pane at a time: `phone-strip.spec.ts`), or the Pinned group.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { demoReady, openDemo } from './demo'

const tabBar = (page: Page) => page.getByRole('navigation', { name: 'Pinned sessions' })
const tabs = (page: Page) => page.locator('[data-tab-id]')
const pinned = (page: Page) => page.locator('[data-component="session list"] section[aria-label="Pinned"]')
const session = (page: Page) => page.locator('[data-component="session"]')
const left = (page: Page, id: string) =>
  page.locator(`[data-tab-id="demo/${id}"]`).evaluate((el) => Math.round(el.getBoundingClientRect().left))

type Size = readonly [width: number, height: number]
const touch = (browser: Browser, path: string, [width, height]: Size, screen: Size = [width, height]) =>
  openDemo(browser, path, { viewport: { width, height }, screen: { width: screen[0], height: screen[1] }, hasTouch: true, isMobile: true })
/** Folded, unfolded or turned: Playwright gives the page a screen of the same size. Until the page has drawn at it: a real
 *  window gives a page a frame at each size, Playwright's override does not. Two sizes within one frame, and the browser
 *  has cut the strip's scroll at the wider one while no observer ever hears of it. */
async function turn(page: Page, [width, height]: Size) {
  await page.setViewportSize({ width, height })
  await page.evaluate(() => new Promise((drawn) => requestAnimationFrame(() => requestAnimationFrame(drawn))))
}

/** Tabs and no Pinned group, or the other way round; the bar over the session alone where the list is beside it. `strip`: in
 *  the list, on its page or in its drawer. */
async function expectTabs(page: Page, shown: boolean | 'strip') {
  await expect(tabs(page)).toHaveCount(shown ? 7 : 0)
  await expect(pinned(page)).toHaveCount(shown ? 0 : 1)
  await expect(page.locator('[data-component="session list"] [data-component="session tabs"]')).toHaveCount(shown === 'strip' ? 1 : 0)
  if (shown !== true) return
  const width = page.viewportSize()!.width
  // Asked until it is so: turned across 48rem, the bar is drawn anew at its other place.
  const bar = () => tabBar(page).evaluate((el) => (({ x, y, right }) => [x, y, right].map(Math.round))(el.getBoundingClientRect()))
  await expect.poll(bar).toEqual([width < 768 ? 0 : 320, 0, width])
  for (const tab of await tabs(page).all()) expect((await tab.boundingBox())!.height).toBe(36)
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0)
}

/** The foldable the bar is made for: the list beside the session either way round. */
const FOLD: Size = [832, 838]

const SIZES: [what: string, size: Size, screen: Size, shown: boolean][] = [
  ['a foldable', FOLD, FOLD, true],
  ['a foldable sideways', [923, 745], [923, 745], true],
  ['the smallest foldable', [692, 717], [692, 717], true],
  ['a tall one', [673, 841], [673, 841], true],
  ['just large enough', [600, 767], [600, 767], true],
  ['just too small', [599, 768], [599, 768], false],
  ['the list just beside', [768, 600], [768, 600], true],
  ['the list not yet beside', [767, 768], [767, 768], true],
  ['folded', [411, 914], [411, 914], false],
]
/** Without room for tabs: the strip while one pane shows at a time, else the Pinned group. */
const without = (width: number) => (width < 768 ? 'strip' : false)
for (const [what, size, screen, shown] of SIZES)
  test(`${what}, ${size.join('x')}: ${shown ? 'tabs' : 'no tabs over the session'}, on the list and on a session, both ways round`, async ({
    browser,
  }) => {
    for (const path of ['?pins#/', '?pins#/d/demo/s/docs']) {
      const page = await touch(browser, path, size, screen)
      await expectTabs(page, shown || without(size[0]))
      await turn(page, [size[1], size[0]])
      await expectTabs(page, shown || without(size[1]))
      await page.context().close()
    }
  })

test('a split screen: tabs while the window has 600 px of a large screen, the list’s strip with less', async ({ browser }) => {
  for (const [width, shown] of [
    [599, 'strip'],
    [600, true],
  ] as const) {
    const page = await touch(browser, '?pins#/d/demo/s/docs', [width, 820], [1180, 820])
    await expectTabs(page, shown)
    await page.context().close()
  }
})

test('the on-screen keyboard leaves the bar, and ten lines of the terminal or more', async ({ browser }) => {
  const page = await touch(browser, '?pins#/d/demo/s/docs', [692, 397], [692, 717])
  await expectTabs(page, true)
  expect((await page.getByRole('log').first().boundingBox())!.height).toBeGreaterThanOrEqual(180)
  await page.context().close()
})

test('nothing pinned: no bar, and no room held for one', async ({ browser }) => {
  const page = await touch(browser, '#/d/demo/s/docs', [692, 717])
  await expect(session(page)).toBeVisible()
  await expect(tabBar(page)).toHaveCount(0)
  expect((await session(page).boundingBox())!.y).toBe(0)
  await page.context().close()
})

for (const unfolded of [FOLD, [692, 717]] as const)
  test(`folded and unfolded with a session open (${unfolded.join('x')}): the same page, its draft, its places, one terminal`, async ({
    browser,
  }) => {
    const page = await touch(browser, '?pins&sessions=60#/d/demo/s/docs', unfolded)
    await expectTabs(page, true)
    // Its first content is there, so its first and only asking is over. By a line that stays: the demo's turn ends after 17 s.
    await expect(page.getByRole('log').first()).toContainText('Ask Codex to do anything')
    await page.evaluate(async () => {
      const { DemoSocket } = await import('/src/demo/socket.ts' as string)
      const asked: string[] = []
      const send = DemoSocket.prototype.send
      DemoSocket.prototype.send = function (this: unknown, raw: string) {
        const { type, topic } = JSON.parse(raw)
        if (type !== 'ping') asked.push(`${type} ${topic}`)
        return send.call(this, raw)
      }
      Object.assign(window, { asked })
    })
    const box = page.getByPlaceholder('Message the agent')
    await box.fill('A draft, half written')
    // The same elements after: nothing was drawn anew.
    await session(page).evaluate((el) => (el.dataset.same = 'session'))
    const listed = page.locator('[data-component="session list"] .overflow-y-auto').first()
    const beside = unfolded[0] >= 768
    if (beside) {
      await listed.evaluate((el) => (el.scrollTop = 900))
      await page.waitForTimeout(400)
      await listed.evaluate((el) => (el.dataset.same = 'list'))
    }
    const before = beside ? await listed.evaluate((el) => el.scrollTop) : 0
    const log = page.getByRole('log').first()
    await log.evaluate((el) => (el.scrollTop = el.scrollHeight))
    const url = page.url()

    for (const [size, shown] of [
      [[411, 914], 'strip'],
      [unfolded, true],
      [[unfolded[1], unfolded[0]], true],
      [unfolded, true],
    ] as [Size, boolean | 'strip'][]) {
      await turn(page, size)
      await expectTabs(page, shown)
      expect(page.url()).toBe(url)
      await expect(session(page)).toHaveAttribute('data-same', 'session')
      await expect(box).toHaveValue('A draft, half written')
      await expect.poll(() => log.evaluate((el) => Math.round(el.scrollHeight - el.clientHeight - el.scrollTop))).toBeLessThanOrEqual(2)
    }
    if (beside) {
      await expect(listed).toHaveAttribute('data-same', 'list')
      await expect.poll(() => listed.evaluate((el) => el.scrollTop)).toBe(before)
    }
    expect(await page.evaluate(() => (window as never as { asked: string[] }).asked)).toEqual([])
    await page.context().close()
  })

/** Fingers through the browser's own touch input. Each step: where they are (none: lifted), then a wait. */
type Point = { x: number; y: number }
async function fingers(
  page: Page,
  steps: [Point[], wait?: number][],
  pause: (ms: number) => Promise<unknown> = (ms) => page.waitForTimeout(ms),
) {
  const cdp = await page.context().newCDPSession(page)
  let down = 0
  for (const [touchPoints, wait = 16] of steps) {
    const type = touchPoints.length > down ? 'touchStart' : touchPoints.length < down ? 'touchEnd' : 'touchMove'
    down = touchPoints.length
    await cdp.send('Input.dispatchTouchEvent', { type, touchPoints: touchPoints.map((p, id) => ({ ...p, id })) })
    await pause(wait)
  }
  await cdp.detach()
}
/** One finger: `held` ms still, then moved by `dx`, `dy` in steps, and let go. */
const finger = (page: Page, from: Point, dx: number, dy = 0, held = 0, pause?: (ms: number) => Promise<unknown>) =>
  fingers(
    page,
    [
      [[from], held],
      ...Array.from({ length: dx || dy ? 12 : 0 }, (_, i): [Point[]] => [
        [{ x: from.x + (dx * (i + 1)) / 12, y: from.y + (dy * (i + 1)) / 12 }],
      ]),
      [[]],
    ],
    pause,
  )
const middle = async (page: Page, id: string) => {
  const box = (await page.locator(`[data-tab-id="demo/${id}"]`).boundingBox())!
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 }
}
const order = (page: Page) => tabs(page).evaluateAll((all) => all.map((el) => el.dataset.tabId!.replace('demo/', '')))
const lifted = (page: Page) => page.locator('.cursor-grabbing.shadow-card')
const LIFT = 250 // ms held, and a tab is lifted
const HOLD = 400

/** A swipe that reached the page as a hold, for the machine was busy: it says nothing about swipes. */
class Held extends Error {}
/** `finger`, meant as a swipe. How long it lay still is asked of the page's own events, before anyone looks at the bar. */
async function swipe(page: Page, from: Point, dx: number, rest: number) {
  await page.evaluate(() => {
    const w = window as unknown as { rested?: { sent: number; handled: number } }
    w.rested = undefined
    const once = { once: true, capture: true, passive: true }
    const down = ({ timeStamp }: Event) => {
      const at = performance.now()
      addEventListener('touchmove', (e) => (w.rested = { sent: e.timeStamp - timeStamp, handled: performance.now() - at }), once)
    }
    addEventListener('touchstart', down, once)
  })
  // Not the page's own wait: in a busy page that is longer.
  await finger(page, from, dx, 0, rest, (ms) => new Promise((done) => setTimeout(done, ms)))
  const rested = await page.evaluate(() => (window as unknown as { rested?: { sent: number; handled: number } }).rested)
  if (!rested) throw new Error('the page got no touch, or no move')
  const { sent, handled } = rested
  const held = sent >= LIFT
  console.log(
    `swipe by ${dx}, rest ${rest}: lay still ${sent.toFixed(1)} ms, handled ${handled.toFixed(1)} ms apart${held ? ': VOID, a hold' : ''}`,
  )
  if (held) throw new Held(`${sent.toFixed(1)} ms`)
}

/** The bar as it was, once all is still: its order and place, the page it was over, no menu, no drawer. */
async function asBefore(page: Page, act: () => Promise<unknown>) {
  const state = async () => ({ order: await order(page), first: await left(page, 'laptop~web-pm'), url: page.url() })
  const before = await state()
  await act()
  await page.waitForTimeout(700) // past the drop's slide, and the click a finger ends with
  expect(await state()).toEqual(before)
  await expect(tabs(page)).toHaveCount(7)
  await expect(lifted(page)).toHaveCount(0)
  await expect(page.locator('[role="dialog"][aria-modal="true"], [role="menu"]')).toHaveCount(0)
}

for (const [where, path, size] of [
  ['the list', '?pins#/', [692, 717]],
  ['a session with two views', '?pins#/d/demo/s/web-app', FOLD],
] as const) {
  test(`over ${where}, a swipe along the bar scrolls it, begun at once or after a rest, and opens no drawer`, async ({ browser }) => {
    test.setTimeout(90_000) // three pages for each rest
    const swipes = async (page: Page, rest: number) => {
      await expectTabs(page, true)
      const at = await left(page, 'laptop~web-pm')
      await asBefore(page, async () => {
        await swipe(page, await middle(page, 'lead'), -160, rest)
        await expect.poll(() => left(page, 'laptop~web-pm')).toBeLessThan(at - 50)
        await page.waitForTimeout(500)
        await swipe(page, await middle(page, 'lead'), 250, rest)
        await expect.poll(() => left(page, 'laptop~web-pm')).toBe(at)
      })
      await asBefore(page, async () => swipe(page, await middle(page, 'lead'), 200, rest)) // at its start already
    }
    for (const rest of [0, 80]) {
      const held: string[] = []
      for (let done = false; !done;) {
        const page = await touch(browser, path, size)
        try {
          await swipes(page, rest)
          done = true
        } catch (e) {
          // Only a hold is done again, whether or not the bar scrolled. A swipe that did not scroll it fails at once.
          if (!(e instanceof Held)) throw e
          if (held.push(e.message) === 3) throw new Error(`the machine was too slow for a rest of ${rest} ms: ${held.join(', ')}`)
        }
        await page.context().close()
      }
    }
  })

  test(`over ${where}, a tab held and let go stays where it was, and opens nothing`, async ({ browser }) => {
    test.setTimeout(90_000) // eight gestures, each looked at once all is still
    const page = await touch(browser, path, size)
    await expectTabs(page, true)
    const at = await middle(page, 'pm')
    await asBefore(page, () => finger(page, at, 0, 0, HOLD))
    for (const [dx, dy] of [
      [20, 0],
      [-20, 10],
      [0, 120],
    ] as const)
      await asBefore(page, () => finger(page, at, dx, dy, HOLD))
    // The ones at the edges of what shows: the strip does not go on under a finger that means to keep still.
    for (const [id, by] of [
      ['laptop~web-pm', 0],
      ['laptop~mobile-push', 0],
      ['laptop~mobile-push', 15],
      ['laptop~mobile-push', -15],
    ] as const) {
      const edge = await middle(page, id)
      await asBefore(page, () => fingers(page, [[[edge], HOLD], [[{ ...edge, x: edge.x + by }], 900], [[]]]))
    }
    await page.context().close()
  })
}

test('a held tab shows that it is lifted before it moves; moved over the one before, it stays there', async ({ browser }) => {
  const page = await touch(browser, '?pins#/d/demo/s/docs', FOLD)
  await expectTabs(page, true)
  const [from, first, url] = [await middle(page, 'pm'), await order(page), page.url()]
  const seen = expect(lifted(page)).toHaveCount(1)
  await fingers(page, [[[from], 500], ...[30, 60, 90, 115].map((by): [Point[], number] => [[{ ...from, x: from.x - by }], 60]), [[]]])
  await seen
  const at = first.indexOf('pm')
  const moved = [...first]
  moved.splice(at - 1, 0, ...moved.splice(at, 1))
  await expect.poll(() => order(page)).toEqual(moved)
  await page.waitForTimeout(600)
  expect(page.url()).toBe(url)
  await page.context().close()
})

test('a tab dragged over another is put back: let go off the bar, a second finger, the app left', async ({ browser }) => {
  const page = await touch(browser, '?pins#/d/demo/s/docs', FOLD)
  await expectTabs(page, true)
  const from = await middle(page, 'pm')
  const over = { ...from, x: from.x - 115 }
  const drag: [Point[], number?][] = [
    [[from], HOLD],
    [[{ ...from, x: from.x - 50 }], 60],
    [[over], 120],
  ]
  await asBefore(page, () => fingers(page, [...drag, [[{ ...over, y: from.y + 150 }], 60], [[]]]))
  await expect(page.getByText('Put back.', { exact: true })).toBeAttached()
  const other = { x: 400, y: 400 }
  await asBefore(page, () => fingers(page, [...drag, [[over, other], 60], [[over], 60], [[]]]))
  await asBefore(page, async () => {
    const dragged = fingers(page, [...drag, [[over], 1000], [[]]])
    await expect(lifted(page)).toHaveCount(1)
    await page.waitForTimeout(300)
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))) // a call, another app
    await expect(lifted(page)).toHaveCount(0)
    await dragged
  })
  await page.context().close()
})

test('a finger taps a tab: its session opens, stays pinned, and no × is under it', async ({ browser }) => {
  const page = await touch(browser, '?pins#/', FOLD)
  await expectTabs(page, true)
  for (const id of ['lead', 'pm']) {
    const at = (await page.locator(`[data-tab-id="demo/${id}"]`).boundingBox())!
    await page.touchscreen.tap(Math.min(at.x + at.width, FOLD[0]) - 12, at.y + 22)
    await expect(page).toHaveURL(new RegExp(`/s/${id}`))
    await expect(session(page)).toBeVisible()
    await expectTabs(page, true)
    await expect(tabBar(page).getByRole('button', { name: /^Unpin/ })).toHaveCount(0)
  }
  // Where a finger unpins: the open session's menu.
  const menu = page.locator('[data-component="session header"]').getByRole('button', { name: 'More actions' })
  await expect(menu).toHaveCount(1)
  await menu.tap()
  await page.getByRole('menuitem', { name: 'Unpin' }).tap()
  await expect(tabs(page)).toHaveCount(6)
  await expect(page).toHaveURL(/\/s\/pm/)
  await page.context().close()
})

/** How far the open tab sticks out of the strip on either side; 0: in full view. */
const outOfView = (page: Page) =>
  tabBar(page).evaluate((nav) => {
    const strip = nav.querySelector('[data-scroll-row]')!.getBoundingClientRect()
    const tab = nav.querySelector('[data-tab-active]')?.getBoundingClientRect()
    return tab ? Math.round(Math.max(0, strip.left - tab.left, tab.right - strip.right)) : 'no open tab'
  })
const inView = (page: Page) => expect.poll(() => outOfView(page)).toBe(0)
const scrollStrip = (page: Page, to: number) =>
  tabBar(page).evaluate((nav, x) => void (nav.querySelector('[data-scroll-row]')!.scrollLeft = x), to)
const LAST = 'nightly-train'

// Brought in only as far as it was cut: in the middle, the second tap would be on another tab.
for (const text of ['100%', '130%'])
  test(`a tab cut at the strip’s edge and tapped twice, with text at ${text}: it opens in full view, and stays under the finger`, async ({
    browser,
  }) => {
    const page = await touch(browser, '?pins#/', FOLD)
    await page.addStyleTag({ content: `html { font-size: ${text} }` })
    for (const [id, edge, cut] of [
      ['laptop~mobile-push', 'right', 20],
      ['web-app', 'left', 20],
      ['bill-lead', 'right', 20],
      ['pm', 'left', 20],
      ['laptop~mobile-push', 'right', 0], // whole, until the open one is wider
    ] as const) {
      const spot = await tabBar(page).evaluate(
        (nav, [id, edge, cut]) => {
          const strip = nav.querySelector('[data-scroll-row]')!
          const box = strip.getBoundingClientRect()
          const its = () => nav.querySelector(`[data-tab-id="demo/${id}"]`)!.getBoundingClientRect()
          strip.scrollLeft += edge === 'right' ? its().right - box.right - cut : its().left - box.left + cut
          const is = Math.round(edge === 'right' ? its().right - box.right : box.left - its().left)
          return { is, x: edge === 'right' ? box.right - 6 : box.left + 6 }
        },
        [id, edge, cut] as const,
      )
      expect(Math.abs(spot.is - cut)).toBeLessThanOrEqual(1) // a browser may scroll by whole pixels
      for (let taps = 1; taps <= 2; taps++) {
        await page.touchscreen.tap(spot.x, 22)
        await page.waitForTimeout(300) // the strip has moved by then
        await expect(page).toHaveURL(new RegExp(`/s/${id}(\\?|$)`))
        await inView(page)
        expect(
          await page.evaluate((x) => document.elementFromPoint(x, 22)?.closest('[data-tab-id]')?.getAttribute('data-tab-id'), spot.x),
        ).toBe(`demo/${id}`)
      }
    }
    await page.context().close()
  })

test('the open tab, scrolled out of view, comes to the middle when the screen is turned', async ({ browser }) => {
  const page = await touch(browser, '?pins#/d/demo/s/lead', FOLD)
  await inView(page)
  await scrollStrip(page, 0)
  await tabBar(page).evaluate((nav) => (nav.querySelector<HTMLElement>('[data-tab-id="demo/laptop~web-pm"]')!.style.minWidth = '600px'))
  await expect.poll(() => outOfView(page)).toBeGreaterThan(128)
  await page.setViewportSize({ width: 790, height: 880 })
  await expect
    .poll(() =>
      tabBar(page).evaluate((nav) => {
        const [strip, tab] = [nav.querySelector('[data-scroll-row]')!, nav.querySelector('[data-tab-active]')!].map((el) =>
          el.getBoundingClientRect(),
        )
        return Math.round(Math.abs(strip!.left + strip!.right - tab!.left - tab!.right) / 2)
      }),
    )
    .toBeLessThanOrEqual(1)
  await page.context().close()
})

test('the open tab is in view however its session opened, turned, folded, and wherever its place goes', async ({ browser }) => {
  const page = await touch(browser, `?pins&keep#/d/demo/s/${LAST}`, FOLD)
  await expectTabs(page, true)
  await inView(page) // a link or a notification, at the start
  await page.reload()
  await demoReady(page)
  await expectTabs(page, true)
  await inView(page)
  await page.locator('[data-component="session list"] [data-row="demo/web-app"] [data-row-link]').first().tap()
  await expect(page).toHaveURL(/web-app/)
  await inView(page)
  await page.goBack()
  await expect(page).toHaveURL(new RegExp(LAST))
  await inView(page)
  for (const size of [[923, 745], FOLD, [692, 717], FOLD, [411, 914], FOLD] as Size[]) {
    await turn(page, size)
    await expect(tabs(page)).toHaveCount(7) // folded, in the list's drawer
    if (size[0] >= 600) await inView(page)
  }
  // Its place, as another window of this browser moves it: to the start, and back to the end.
  const place = (first: boolean) =>
    page.evaluate(
      async ([id, first]) => {
        const { useSessionTabs } = await import('/src/features/sessions/tabs-store.ts' as string)
        const rest = useSessionTabs.getState().order.filter((k: string) => k !== id)
        useSessionTabs.getState().setOrder(first ? [id, ...rest] : [...rest, id])
      },
      [`demo/${LAST}`, first] as const,
    )
  for (const first of [true, false]) {
    await place(first)
    await expect.poll(async () => (await order(page)).at(first ? 0 : -1)).toBe(LAST)
    await inView(page)
  }
  await page.context().close()
})

/** A session renamed elsewhere. */
const rename = (page: Page, id: string, name: string) =>
  page.evaluate(
    ([id, name]) =>
      fetch(`https://daemon.demo.invalid/v1/sessions/${id}`, {
        method: 'PATCH',
        headers: { Authorization: 'Bearer demo', 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      }).then((r) => r.ok),
    [id, name] as const,
  )

test('a reader who scrolled the strip is left there: not brought back on news, nor under a finger', async ({ browser }) => {
  const page = await touch(browser, `?pins#/d/demo/s/${LAST}`, FOLD)
  await expectTabs(page, true)
  await inView(page)
  await scrollStrip(page, 0)
  expect(await outOfView(page)).toBeGreaterThan(50)
  expect(await rename(page, 'web-app', 'Shop')).toBe(true)
  await expect(page.locator('[data-tab-id="demo/web-app"]')).toContainText('Shop')
  await page.waitForTimeout(400)
  expect(await left(page, 'laptop~web-pm')).toBe(320)
  // Turned with a finger holding a tab: only once it is lifted.
  const at = await middle(page, 'web-app')
  const held = fingers(page, [[[at], 60], [[at], 1800], [[]]])
  await expect(lifted(page)).toHaveCount(1)
  await turn(page, [923, 745])
  await page.waitForTimeout(500)
  expect(await outOfView(page)).toBeGreaterThan(50)
  await held
  await inView(page)
  await page.waitForTimeout(300)
  await expect(page).toHaveURL(new RegExp(LAST)) // the turn called the drag off: the finger lifted then opens nothing
  await page.context().close()
})

// 36 px to the eye, 42 for a finger: the rest is over the edge of what is below, where nothing may be.
for (const [what, path, size] of [
  ['a conversation', `?pins#/d/demo/s/${LAST}`, FOLD],
  ['a terminal', '?pins#/d/demo/s/docs', FOLD],
  ['a session with the list closed', '?pins#/d/demo/s/web-app', [692, 717]],
  ['the list', '?pins#/', [692, 717]],
] as const)
  test(`a tab is reached 5 px under the bar, and takes no touch from ${what}`, async ({ browser }) => {
    const page = await touch(browser, path, size)
    await expectTabs(page, true)
    const hit = () =>
      tabBar(page).evaluate((nav) => {
        const bar = nav.getBoundingClientRect()
        const row = nav.querySelector('[data-scroll-row]')!.getBoundingClientRect()
        const of = (x: number, y: number) => document.elementFromPoint(x, y)?.closest('[data-tab-id]')?.getAttribute('data-tab-id')
        const tab = [...nav.querySelectorAll('[data-tab-id]')].find((t) => t.getBoundingClientRect().left >= row.left)!
        const x = tab.getBoundingClientRect().left + 40
        const top = tab.getBoundingClientRect().top
        const own = 'button, a, input, textarea, h1, [role=button], [role=radio], [role=log], [data-row]'
        const lost = [...document.querySelectorAll<HTMLElement>(own)].filter((el) => {
          const box = el.getBoundingClientRect()
          if (nav.contains(el) || !box.width || box.right <= bar.left || box.left >= bar.right || box.top < bar.bottom - 1) return false
          const [from, to] = [Math.max(box.left, bar.left) + 1, Math.min(box.right, bar.right) - 1]
          return [from, (from + to) / 2, to].some((at) => nav.contains(document.elementFromPoint(at, box.top + 0.5)))
        })
        return {
          reached: [1, 35, 41].map((y) => of(x, top + y) === tab.getAttribute('data-tab-id')),
          past: of(x, top + 44) ?? null,
          lost: lost.map((el) => el.getAttribute('aria-label') ?? el.textContent),
        }
      })
    await expect.poll(hit).toEqual({ reached: [true, true, true], past: null, lost: [] })
    await page.context().close()
  })

test('the open tab stays in view when one before it gets its project beside its name', async ({ browser }) => {
  const page = await touch(browser, `?pins#/d/demo/s/${LAST}`, FOLD)
  await expectTabs(page, true)
  await inView(page)
  const width = async () => Math.round((await page.locator('[data-tab-id="demo/bill-lead"]').boundingBox())!.width)
  const before = await width()
  expect(await rename(page, 'bill-lead', 'tech lead')).toBe(true) // as another tab is named, in another project
  await expect.poll(width).toBeGreaterThan(before)
  await inView(page)
  await page.context().close()
})

test('the switch is offered unfolded, and takes the bar away for the Pinned group', async ({ browser }) => {
  const page = await touch(browser, '?pins#/settings/sessions', [692, 717])
  const toggle = page.getByRole('switch', { name: 'Pinned sessions as tabs' })
  await expect(toggle).toHaveAttribute('aria-checked', 'true')
  await toggle.tap()
  await page.evaluate(() => (location.hash = '#/'))
  await expectTabs(page, false)
  await page.context().close()
})

test('a notch or a status bar: its room is taken once, over the bar', async ({ browser }) => {
  const page = await touch(browser, '?pins#/d/demo/s/docs', [692, 717])
  await expectTabs(page, true)
  const header = page.locator('[data-component="session header"]')
  const was = (await header.boundingBox())!.y
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Emulation.setSafeAreaInsetsOverride', { insets: { top: 40, topMax: 40, left: 0, right: 0, bottom: 0 } } as never)
  await expect.poll(async () => (await tabBar(page).boundingBox())!.y).toBe(40)
  expect((await header.boundingBox())!.y).toBe(was + 40)
  await page.context().close()
})
