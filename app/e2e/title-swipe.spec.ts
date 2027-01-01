// A finger drawn sideways along the open session's title bar goes to the tab beside it, with the browser's own touch input:
// on a phone, held either way, and on a foldable unfolded, where the tabs show.
import { expect, type CDPSession, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'
import { keepFingerTimes, tellFingerTimes } from './finger-times'

test.afterEach(({ browser }, info) => tellFingerTimes(browser, info))

const at = (width: number, height: number, screen = { width, height }) => ({
  viewport: { width, height },
  screen,
  hasTouch: true,
  isMobile: true,
})
const SIZES = [
  ['a phone', at(360, 780)],
  ['a phone held sideways', at(780, 360)],
  ['a foldable unfolded', at(832, 838)],
] as const
const [PHONE, UNFOLDED] = [SIZES[0][1], SIZES[2][1]]

const ORDER = 'muxtower.session-tabs' // the demo's own prefix is put on it in the page
/** The tabs' order, as this browser keeps it: the ids alone. */
const tabs = async (page: Page) => {
  const kept = () =>
    page.evaluate(
      (key) => ((JSON.parse(localStorage.getItem(key) ?? '{}') as { state?: { order?: string[] } }).state?.order ?? []) as string[],
      ORDER,
    )
  await expect.poll(async () => (await kept()).length).toBe(7)
  return (await kept()).map((key) => key.replace('demo/', ''))
}
const title = (page: Page) => page.locator('[data-component="session header"] [data-title-block]')
const heading = (page: Page) => title(page).getByRole('heading')
const over = (page: Page) => page.locator('[data-component="title swipe"]')
const shownAt = (page: Page) => page.evaluate(() => /\/s\/([^?]+)/.exec(location.hash)?.[1] ?? '')
const arrived = async (page: Page, id: string) => {
  await expect.poll(() => shownAt(page)).toBe(id)
  await expect(over(page)).toHaveCount(0)
  await expect.poll(() => title(page).evaluate((el) => el.getAnimations({ subtree: true }).length)).toBe(0)
}

/** The list, drawn after the conversation, has gone to the session too: on a slow page well after `arrived`. */
const listArrived = (page: Page) =>
  expect
    .poll(
      () =>
        page.evaluate(async () => {
          const { useListFollow } = await import('/src/features/sessions/follow-store.ts' as string)
          return useListFollow.getState().to as string | null
        }),
      { message: 'the list went to the session', timeout: 10_000 },
    )
    .toBeNull()

/** The title bar as it is without a finger: nothing over it, nothing moved, hidden or cut off, all of `id`'s lines shown. */
const atRest = async (page: Page, id: string, why = '') => {
  const left = () =>
    page.evaluate(() => {
      const block = document.querySelector<HTMLElement>('[data-component="session header"] [data-title-block]')
      const lines = [...(block?.children ?? [])] as HTMLElement[]
      return {
        over: document.querySelectorAll('[data-component="title swipe"]').length,
        moving: block?.getAnimations({ subtree: true }).filter((a) => a instanceof Animation && !(a instanceof CSSAnimation)).length,
        cut: block?.style.overflowX,
        lines: lines.map((l) =>
          [getComputedStyle(l).transform, getComputedStyle(l).visibility, l.getBoundingClientRect().height > 0].join(),
        ),
      }
    })
  await expect.poll(left, why).toEqual({ over: 0, moving: 0, cut: '', lines: ['none,visible,true', 'none,visible,true'] })
  await expect.poll(() => shownAt(page), why).toBe(id)
  await expect(page.locator(`section[aria-label] [data-component="session header"]`), why).toHaveCount(1)
}

class Finger {
  private x = 0
  private y = 0
  constructor(private readonly cdp: CDPSession) {}
  private send = (type: 'touchStart' | 'touchMove' | 'touchEnd', touchPoints: { x: number; y: number }[]) =>
    this.cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
  async down(x: number, y: number) {
    ;[this.x, this.y] = [x, y]
    await this.send('touchStart', [{ x, y }])
  }
  async by(dx: number, dy = 0, steps = 8) {
    for (let i = 1; i <= steps; i++) {
      await this.send('touchMove', [{ x: this.x + (dx * i) / steps, y: this.y + (dy * i) / steps }])
      await new Promise((next) => setTimeout(next, 12))
    }
    ;[this.x, this.y] = [this.x + dx, this.y + dy]
  }
  /** Let go while it moves: its last move and the lift are sent together, as more than 100 ms between them, which a busy
   *  machine can take, is a finger that stopped (`Speed`). Half the way in that move, so that it is quick however late it is. */
  async flick(dx: number) {
    await this.by(dx / 2)
    this.x += dx / 2
    await Promise.all([this.send('touchMove', [{ x: this.x, y: this.y }]), this.send('touchEnd', [])])
  }
  /** The system takes the finger away: a call, a gesture of its own. */
  cancel = () => this.cdp.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] })
  /** Another finger beside it, for a moment. */
  async second() {
    await this.send('touchStart', [{ x: this.x, y: this.y }, { x: this.x + 60, y: this.y + 200 }]) // prettier-ignore
  }
  /** `held`: it stops before it lifts, so that only how far it went counts. */
  async up(held = false) {
    if (held) await new Promise((next) => setTimeout(next, 200))
    await this.send('touchEnd', [])
  }
}
async function open(page: Page, id: string, query = '?pins') {
  await keepFingerTimes(page)
  await openDemo(page, `${query}#/d/demo/s/${id}`)
  await routeDrawn(heading(page))
  return new Finger(await page.context().newCDPSession(page))
}
/** The finger on the middle of the title; how wide that is. */
async function press(page: Page, finger: Finger) {
  const box = (await title(page).boundingBox())!
  await finger.down(box.x + box.width / 2, box.y + box.height / 2)
  return box
}
/** From the middle of the title, `share` of its width to the right (or, below 0, to the left), and let go. */
async function swipe(page: Page, finger: Finger, share: number, held = false) {
  const box = await press(page, finger)
  await finger.by(box.width * share)
  await finger.up(held)
}

for (const [name, size] of SIZES)
  test(`${name}: to the left the next tab, to the right the one before, in place of the page shown`, async ({ browser }) => {
    const page = await (await browser.newContext(size)).newPage()
    const finger = await open(page, 'web-app')
    const order = await tabs(page)
    const here = order.indexOf('web-app')
    const steps = await page.evaluate(() => history.length)
    await swipe(page, finger, -0.45, true)
    await arrived(page, order[here + 1]!)
    await swipe(page, finger, 0.45, true)
    await arrived(page, 'web-app')
    await swipe(page, finger, 0.3, true) // short of a third, and stopped for longer than 100 ms: no flick, it goes back
    await atRest(page, 'web-app', 'stopped')
    await finger.flick((await press(page, finger)).width * 0.3) // as short, but let go as it moves
    await arrived(page, order[here - 1]!)
    expect(await page.evaluate(() => history.length)).toBe(steps)
    if (size === UNFOLDED) await expect(page.locator(`[data-tab-id="demo/${order[here - 1]}"] a[aria-current="page"]`)).toBeInViewport()
  })

test('the title follows the finger, the next one’s name beside it; let go too early it goes back, and nothing has changed', async ({
  browser,
}) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  const finger = await open(page, 'web-app')
  const [box, name] = [(await title(page).boundingBox())!, (await heading(page).boundingBox())!]
  await finger.down(box.x + box.width / 2, box.y + box.height / 2)
  await finger.by(-50)
  await expect.poll(async () => Math.round((await heading(page).boundingBox())!.x - name.x)).toBe(-50)
  const coming = over(page).locator('span').first()
  await expect.poll(async () => Math.round((await coming.boundingBox())!.x)).toBe(Math.round(box.x + box.width + 24 - 50))
  await finger.by(0, 60) // drifting down: still the same swipe
  expect(await shownAt(page)).toBe('web-app')
  await finger.up(true)
  await expect(over(page)).toHaveCount(0)
  await expect.poll(async () => Math.round((await heading(page).boundingBox())!.x - name.x)).toBe(0)
  expect(await shownAt(page)).toBe('web-app')
})

test('no further than the first and the last tab; from a session that is none, to the first or the last', async ({ browser }) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  const finger = await open(page, 'shop-api')
  const order = await tabs(page)
  await swipe(page, finger, 0.45, true)
  await arrived(page, order.at(-1)!)
  // Where the title is as the finger lifts, once the swipe has heard of it.
  await page.evaluate(() => {
    const w = window as unknown as { lifted: number[] }
    w.lifted = []
    addEventListener('touchend', () => {
      const line = document.querySelector('[data-component="session header"] [data-title-block]')!.children[0]!
      w.lifted.push(line.getAnimations().length && Math.round(new DOMMatrixReadOnly(getComputedStyle(line).transform).m41))
    })
  })
  const lifted = () => page.evaluate(() => (window as unknown as { lifted: number[] }).lifted.at(-1)!)
  await swipe(page, finger, -0.45) // nothing after it: the title gives a little, and goes back from there
  expect(await lifted()).toBeLessThan(-10)
  await atRest(page, order.at(-1)!)
  // A finger on it again before it is back has it for good.
  await swipe(page, finger, -0.45)
  const box = (await title(page).boundingBox())!
  await finger.down(box.x + box.width / 2, box.y + 9)
  await finger.by(-60, 0, 3)
  await page.waitForTimeout(600)
  const at = () => title(page).evaluate((el) => new DOMMatrixReadOnly(getComputedStyle(el.children[0]!).transform).m41)
  expect(await at()).toBeLessThan(-10)
  await finger.up(true)
  await atRest(page, order.at(-1)!)
  await page.evaluate(() => void (location.hash = '/d/demo/s/shop-api'))
  await expect(heading(page)).toHaveText('shop-api')
  await swipe(page, finger, -0.45, true)
  await arrived(page, order[0]!)
  await swipe(page, finger, 0.45)
  expect(await lifted()).toBeGreaterThan(10)
  await atRest(page, order[0]!)
})

test('a second swipe, begun before the names of the first are gone, has them follow the finger', async ({ browser }) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  await open(page, 'web-app')
  await tabs(page)
  // In one go, as no finger of a test is sure to come in time: the first swipe ends too short, its names on their way back.
  const at = await page.evaluate(async () => {
    const block = document.querySelector<HTMLElement>('[data-component="session header"] [data-title-block]')!
    const { left, top, width } = block.getBoundingClientRect()
    const touch = (type: string, x: number) => {
      const on = new Touch({ identifier: 1, target: block, clientX: left + x, clientY: top + 9 })
      const init = { bubbles: true, cancelable: true, changedTouches: [on], touches: type === 'touchend' ? [] : [on] }
      block.dispatchEvent(new TouchEvent(type, init))
    }
    const wait = (ms: number) => new Promise((done) => setTimeout(done, ms))
    const name = () => document.querySelector('[data-component="title swipe"]')?.lastElementChild?.getBoundingClientRect().left ?? NaN
    const x = width - 8
    touch('touchstart', x)
    touch('touchmove', x - width / 4)
    await wait(150) // held: no flick
    touch('touchend', x - width / 4)
    await wait(30)
    touch('touchstart', x)
    const at: number[] = []
    for (const dx of [15, 30, 45]) {
      touch('touchmove', x - dx)
      await wait(300)
      at.push(Math.round(name() + dx - left - width))
    }
    touch('touchend', x - 45)
    return at
  })
  expect(at).toEqual([at[0], at[0], at[0]])
  expect(at[0]).toBeGreaterThan(0) // the gap between the two names
  await atRest(page, 'web-app')
})

test('the very move that tells the swipe is held, so that the browser begins no scroll of its own; one up or down is not', async ({
  browser,
}) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  await open(page, 'web-app')
  await tabs(page)
  const held = await page.evaluate(() => {
    const block = document.querySelector<HTMLElement>('[data-component="session header"] [data-title-block]')!
    const { left, top, width } = block.getBoundingClientRect()
    const touch = (type: string, dx = 0, dy = 0) => {
      const on = new Touch({ identifier: 1, target: block, clientX: left + width / 2 + dx, clientY: top + 9 + dy })
      const init = { bubbles: true, cancelable: true, changedTouches: [on], touches: type === 'touchend' ? [] : [on] }
      return !block.dispatchEvent(new TouchEvent(type, init))
    }
    return [
      [-12, 0],
      [0, 12],
    ].map(([dx, dy]) => {
      touch('touchstart')
      const held = touch('touchmove', dx, dy)
      touch('touchend')
      return held
    })
  })
  expect(held).toEqual([true, false])
})

test('tabs switched off elsewhere during a swipe: the title is at rest', async ({ browser }) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  const finger = await open(page, 'web-app')
  await tabs(page)
  const box = (await title(page).boundingBox())!
  await finger.down(box.x + box.width / 2, box.y + 9)
  await finger.by(-60)
  await expect(over(page)).toHaveCount(1)
  await page.evaluate(() => {
    const key = 'muxtower.session-tabs'
    const kept = JSON.parse(localStorage.getItem(key)!) as { state: object }
    localStorage.setItem(key, JSON.stringify({ ...kept, state: { ...kept.state, enabled: false } }))
    dispatchEvent(new StorageEvent('storage', { key })) // as another window's change is told
  })
  await expect(over(page)).toHaveCount(0)
  await atRest(page, 'web-app')
  await finger.up(true)
  await atRest(page, 'web-app')
})

test('not from a button, which is not pressed either, nor by the screen’s edge, nor up or down, nor with two fingers', async ({
  browser,
}) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  const finger = await open(page, 'web-app')
  const [box, menu] = [(await title(page).boundingBox())!, (await page.getByRole('button', { name: 'More actions' }).last().boundingBox())!]
  const middle = box.y + box.height / 2
  await finger.down(menu.x + menu.width / 2 - 5, menu.y + menu.height / 2)
  await finger.by(-200)
  await finger.up()
  await finger.down(12, middle)
  await finger.by(200)
  await finger.up()
  await finger.down(box.x + box.width / 2, middle)
  await finger.by(-60, 160)
  await finger.by(-140)
  await finger.up()
  await finger.down(box.x + box.width / 2, middle)
  await finger.by(-60)
  await finger.second() // a pinch
  await finger.by(-100)
  await finger.up()
  await page.waitForTimeout(400)
  expect(await shownAt(page)).toBe('web-app')
  await expect(page.getByRole('menu')).toHaveCount(0)
  await expect(over(page)).toHaveCount(0)
})

for (const [name, size] of [SIZES[0], SIZES[2]] as const)
  test(`${name}: two quick swipes go two tabs on, the second begun while the first one’s session is still on its way`, async ({
    browser,
  }) => {
    const page = await (await browser.newContext(size)).newPage()
    const finger = await open(page, 'web-app')
    const order = await tabs(page)
    const back = order.indexOf('web-app') >= 2 ? 1 : -1
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
    const box = (await title(page).boundingBox())!
    for (const _ of [1, 2]) {
      await finger.down(box.x + box.width / 2, box.y + box.height / 2)
      await finger.by(box.width * 0.4 * back, 0, 4)
      await finger.up()
    }
    await arrived(page, order[order.indexOf('web-app') - 2 * back]!)
  })

test('on a phone the list goes to the session’s group with it, but not one with a search', async ({ browser }) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  const finger = await open(page, 'web-app?chip=product')
  const chip = () => new URLSearchParams(page.url().split('#')[1]!.split('?')[1]).get('chip')
  const order = await tabs(page)
  const groups: (string | null)[] = []
  for (let i = order.indexOf('web-app') + 1; i < order.length; i++) {
    await swipe(page, finger, -0.45, true)
    await arrived(page, order[i]!)
    groups.push(chip())
  }
  expect(new Set(groups).size).toBeGreaterThan(1)
  await page.evaluate(() => void (location.hash = '/d/demo/s/web-app?chip=product&q=web'))
  await expect(heading(page)).toHaveText('web-app')
  await swipe(page, finger, -0.45, true)
  await arrived(page, order[order.indexOf('web-app') + 1]!)
  expect(page.url()).toMatch(/chip=product&q=web$/)
})

test('unfolded, the conversation comes first and the list of its group after it, as for a tab', async ({ browser }) => {
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  const finger = await open(page, 'web-app?chip=product')
  const order = await tabs(page)
  const chosen = page.locator('nav[aria-label="Projects"] a[data-current="true"]')
  await expect(chosen).toHaveText(/^Product/)
  await page.evaluate(() => {
    const [w, seen] = [window as unknown as { seen: string[] }, new Set<string>()]
    w.seen = []
    new MutationObserver(() => {
      const chip = document.querySelector('nav[aria-label="Projects"] a[data-current="true"]')?.textContent ?? 'none'
      const now = `${/\/s\/([^?]+)/.exec(location.hash)?.[1]} ${chip.replace(/\d+$/, '')}`
      if (!seen.has(now)) w.seen.push(now)
      seen.add(now)
    }).observe(document.body, { subtree: true, childList: true, attributes: true })
  })
  let to = order.indexOf('web-app')
  const back = to > order.length / 2 ? 1 : -1
  do {
    to -= back
    await swipe(page, finger, 0.45 * back, true)
    await arrived(page, order[to]!)
    await listArrived(page) // else its old chip is read, and one swipe too many is made
  } while (/^Product/.test((await chosen.textContent({ timeout: 500 }).catch(() => null)) ?? ''))
  const seen = (await page.evaluate(() => (window as unknown as { seen: string[] }).seen)).filter((s) => s.startsWith(`${order[to]} `))
  expect(seen[0]).toBe(`${order[to]} Product`)
  expect(seen).toHaveLength(2)
})

test('with less motion asked for the session only changes; with the tabs switched off nothing does', async ({ browser }) => {
  const page = await (await browser.newContext({ ...PHONE, reducedMotion: 'reduce' })).newPage()
  const finger = await open(page, 'web-app', '?pins&keep')
  const order = await tabs(page)
  const box = (await title(page).boundingBox())!
  const next = order[order.indexOf('web-app') + 1]!
  await finger.down(box.x + box.width / 2, box.y + box.height / 2)
  await finger.by(-box.width * 0.45)
  await expect(over(page)).toHaveCount(0)
  await finger.up(true)
  await arrived(page, next)

  await page.evaluate(() => void (location.hash = '/settings/sessions'))
  const toggle = page.getByRole('switch', { name: 'Pinned sessions as tabs' })
  await routeDrawn(toggle)
  await toggle.tap()
  await expect(toggle).not.toBeChecked()
  await page.evaluate(() => void (location.hash = '/d/demo/s/web-app'))
  await routeDrawn(heading(page))
  await swipe(page, finger, -0.45, true)
  await page.waitForTimeout(400)
  expect(await shownAt(page)).toBe('web-app')
})

test('the ⓘ of the title’s second line: a tap opens it, also one that moves a little; a swipe from it goes on and does not', async ({
  browser,
}) => {
  const page = await (await browser.newContext(PHONE)).newPage()
  const finger = await open(page, 'web-app')
  const order = await tabs(page)
  const info = title(page).locator('button[aria-label="Session details"]')
  const details = page.getByRole('dialog', { name: 'Session details' })
  const middle = async () => {
    const box = (await info.boundingBox())!
    return [box.x + box.width / 2, box.y + box.height / 2] as const
  }
  for (const [dx, dy] of [
    [0, 0],
    [7, 3],
    [-8, 0],
  ] as const) {
    await finger.down(...(await middle()))
    if (dx || dy) await finger.by(dx, dy, 3)
    await finger.up()
    await expect(details, `a tap that moved ${dx}, ${dy}`).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(details).toBeHidden()
    await page.waitForTimeout(300)
  }
  // A swipe that ends where it began is none of a tap either.
  await finger.down(...(await middle()))
  await finger.by(-30)
  await expect(over(page)).toHaveCount(1)
  await finger.by(29)
  await finger.up(true)
  await atRest(page, 'web-app')
  await page.waitForTimeout(400)
  await expect(details).toHaveCount(0)
  await finger.down(...(await middle()))
  await finger.by(-(await title(page).boundingBox())!.width * 0.45)
  await finger.up(true)
  await atRest(page, order[order.indexOf('web-app') + 1]!)
  await page.waitForTimeout(400)
  await expect(details).toHaveCount(0)
})

test('a second swipe begun where the first was goes on, also where the new session has its ⓘ there', async ({ browser }) => {
  test.setTimeout(60_000)
  const page = await (await browser.newContext(UNFOLDED)).newPage()
  const finger = await open(page, 'web-app')
  const order = await tabs(page)
  const here = order.indexOf('web-app')
  const info = title(page).locator('button[aria-label="Session details"]')
  await swipe(page, finger, -0.45, true)
  await atRest(page, order[here + 1]!)
  const its = (await info.boundingBox())!
  const [x, y] = [its.x + its.width / 2, its.y + its.height / 2]
  await swipe(page, finger, 0.45, true)
  await atRest(page, 'web-app')
  const far = (await title(page).boundingBox())!.width * 0.4
  for (let i = 0; i < 5; i++) {
    for (const way of [-1, -1, 1, 1]) {
      await finger.down(x, y)
      await finger.by(far * way)
      await finger.up()
      await page.waitForTimeout(300)
    }
    await atRest(page, 'web-app', `round ${i + 1}`)
  }
  await finger.down(x, y)
  await finger.by(-far)
  await finger.up()
  await page.waitForTimeout(300)
  await finger.down(x, y)
  await finger.by(-far)
  await finger.up()
  await atRest(page, order[here + 2]!)
})

/** In the page: a session deleted, as from another device. */
const GONE = (id: string) =>
  fetch(`https://daemon.demo.invalid/v1/sessions/${id}`, { method: 'DELETE', headers: { Authorization: 'Bearer demo' } }).then(
    (r) => r.status,
  )

// However a swipe ends, the title bar comes back to rest.
for (const [name, size] of [SIZES[0], SIZES[2]] as const) {
  test(`${name}: there and back again before the other session is drawn`, async ({ browser }) => {
    const page = await (await browser.newContext(size)).newPage()
    const finger = await open(page, 'web-app')
    const words = await title(page).innerText()
    await (await page.context().newCDPSession(page)).send('Emulation.setCPUThrottlingRate', { rate: 6 })
    const box = (await title(page).boundingBox())!
    for (const way of [-1, 1, -1, 1]) {
      const far = box.width * 0.42 // past a third: a slowed page may make the finger too slow for a flick
      await finger.down(box.x + 8 + (way < 0 ? far : 0), box.y + 9)
      await finger.by(far * way, 0, 3)
      await finger.up()
    }
    await atRest(page, 'web-app')
    expect(await title(page).innerText()).toBe(words)
  })

  test(`${name}: back again in the same moment, so that the other session’s page is never drawn`, async ({ browser }) => {
    const page = await (await browser.newContext(size)).newPage()
    await open(page, 'web-app')
    await tabs(page)
    const words = await title(page).innerText()
    const drawn = await page.evaluate(async () => {
      const block = document.querySelector<HTMLElement>('[data-component="session header"] [data-title-block]')!
      const { left, top, width } = block.getBoundingClientRect()
      const names = new Set([block.querySelector('h1')!.textContent])
      const watch = new MutationObserver(() => names.add(document.querySelector('[data-component="session header"] h1')?.textContent ?? ''))
      watch.observe(document.body, { subtree: true, childList: true, characterData: true })
      const touch = (type: string, x: number) => {
        const at = new Touch({ identifier: 1, target: block, clientX: left + x, clientY: top + 9 })
        const init = { bubbles: true, cancelable: true, changedTouches: [at], touches: type === 'touchend' ? [] : [at] }
        block.dispatchEvent(new TouchEvent(type, init))
      }
      const far = width * 0.45
      for (const [from, to] of [
        [far + 8, 8],
        [8, far + 8],
      ] as const) {
        touch('touchstart', from)
        touch('touchmove', to)
        await Promise.resolve() // the names are drawn; a page is not, so soon
        touch('touchend', to)
      }
      await new Promise((done) => setTimeout(done, 1000))
      watch.disconnect()
      return [...names]
    })
    expect(drawn).toEqual(['web-app'])
    await atRest(page, 'web-app')
    expect(await title(page).innerText()).toBe(words)
  })

  test(`${name}: the other session gone as the finger lifts`, async ({ browser }) => {
    const page = await (await browser.newContext(size)).newPage()
    const finger = await open(page, 'web-app')
    const order = await tabs(page)
    const next = order[order.indexOf('web-app') + 1]!
    const box = (await title(page).boundingBox())!
    await finger.down(box.x + box.width / 2, box.y + 9)
    await finger.by(-box.width * 0.45)
    await expect(over(page)).toHaveCount(1)
    await page.evaluate(GONE, next)
    await page.waitForTimeout(500)
    await finger.up(true)
    await atRest(page, 'web-app')
  })

  test(`${name}: the system takes the finger away, before the names show and after`, async ({ browser }) => {
    const page = await (await browser.newContext(size)).newPage()
    const finger = await open(page, 'web-app')
    const box = (await title(page).boundingBox())!
    for (const dx of [-6, -box.width * 0.45, box.width * 0.45]) {
      await finger.down(box.x + box.width / 2, box.y + 9)
      await finger.by(dx)
      await finger.cancel()
      await atRest(page, 'web-app', `after ${Math.round(dx)} px`)
    }
    await swipe(page, finger, -0.45, true) // and the next one goes
    await expect.poll(() => shownAt(page)).not.toBe('web-app')
  })
}

for (const [name, from, to] of [
  ['unfolded', PHONE, UNFOLDED],
  ['folded', UNFOLDED, PHONE],
] as const)
  test(`the phone ${name} during a swipe: the names stand where the title now is, and its new width decides`, async ({ browser }) => {
    test.setTimeout(60_000)
    const page = await (await browser.newContext({ ...from, screen: UNFOLDED.screen })).newPage()
    const finger = await open(page, 'web-app')
    const order = await tabs(page)
    const next = order[order.indexOf('web-app') + 1]!
    const half = { ...from.viewport }
    for (const end of ['cancel', 'too short', 'far enough'] as const) {
      await page.setViewportSize(half)
      await atRest(page, 'web-app', `before: ${end}`)
      const box = (await title(page).boundingBox())!
      const wide = to === UNFOLDED
      const x = box.x + box.width * 0.42 + 10
      await finger.down(x, box.y + 9)
      await finger.by(-40)
      await expect(over(page)).toHaveCount(1)
      await page.setViewportSize(to.viewport)
      // The title is made anew for the new width, with no frame without one: asked in between, the one found is gone (null).
      const now = () => title(page).boundingBox()
      await expect
        .poll(async () => {
          const block = await now()
          return block && block.width > box.width
        })
        .toBe(wide)
      await expect
        .poll(async () => {
          const [names, block] = [await over(page).boundingBox(), await now()]
          return names && block && [names.x - block.x, names.y - block.y, names.width - block.width].map(Math.round)
        }, end)
        .toEqual([0, 0, 0])
      const third = (await now())!.width / 3
      await finger.by(-(third * (end === 'far enough' ? 1.15 : 0.85) - 40))
      if (end === 'cancel') await finger.cancel()
      else await finger.up(true)
      await atRest(page, end === 'far enough' ? next : 'web-app', end)
    }
  })
