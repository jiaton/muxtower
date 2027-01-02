// A swipe goes on while an agent rewrites the line under the finger. A touch belongs to the element it began on: taken out of
// the page, that one alone hears the finger's further moves, and nothing around it does (`Pager`). On the demo's made-up hub.
import { expect, type Browser, type Locator, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'

/** One with its conversation before the terminal, at rest in the demo; and one of the test's own with a terminal alone, the
 *  list before it. Nothing is written in them but what a test has written. */
const BOTH = 'docs-site'
const ALONE = 'pages'
const PHONE = { width: 412, height: 915 }
type Clip = { play(id: string, steps: object[]): void; add(fields: object): void }

async function open(browser: Browser, id: string) {
  const context = { viewport: PHONE, hasTouch: true, isMobile: true }
  if (id !== ALONE) return openDemo(browser, `?clip#/d/demo/s/${id}`, context)
  const page = await openDemo(browser, '?clip', context)
  await page.evaluate(
    ([id, off]) => {
      const capabilities = {
        screen: true,
        conversation: false,
        keys: [],
        resize: true,
        ...Object.fromEntries(off.map((name) => [name, false])),
      }
      ;(window as unknown as { muxtowerClip: Clip }).muxtowerClip.add({ id, name: id, cwd: '/home/dev/pages', state: 'busy', capabilities })
      location.hash = `#/d/demo/s/${id}`
    },
    [ALONE, ['terminate', 'rename', 'archive', 'headless', 'images', 'resume', 'interrupt', 'fresh_start']] as const,
  )
  return page
}
const list = (page: Page) => page.locator('[data-drawer][aria-label="Sessions"]')
const output = (page: Page) => page.getByRole('log', { name: 'Session output' })

const play = (page: Page, id: string, step: object) =>
  page.evaluate(([id, step]) => (window as unknown as { muxtowerClip: Clip }).muxtowerClip.play(id, [{ after: 0, ...step }]), [
    id,
    step,
  ] as const)
const add = (page: Page, id: string, lines: string[]) => play(page, id, { add: lines })
/** What stands under the lines it draws anew, as its input box does. */
const UNDER = Array.from({ length: 14 }, () => '  |')
/** The agent at work draws its last lines anew: the `n`th time, `more` at their ends. */
const write = (page: Page, id: string, n: number, more = '') =>
  play(page, id, {
    footer: [...[0, 1, 2, 3].map((at) => `\x1b[33m* Reading the pages it links to, ${n}.${at}${more}\x1b[0m`), ...UNDER],
  })
const reply = (page: Page, id: string, text: string) =>
  play(page, id, { items: [{ seq: 900, kind: 'reply', text, at: '2026-12-01T09:00:00Z', actions: [], images: [], media: [] }] })

/** A finger down on `on`, moved by `dx`, `dy` in twelve steps, and off. `during`: what the agent does once it is down and after each step, the `n`th time. Gives
 *  whether the element it went down on is still in the page at its end. */
async function drag(page: Page, on: Locator, dx: number, dy: number, during?: (n: number) => Promise<void>) {
  await expect(on).toBeInViewport()
  const box = (await on.boundingBox())!
  const [x, y] = [80, box.y + Math.min(box.height / 2, 12)]
  await page.evaluate(() =>
    window.addEventListener('touchstart', (e) => Object.assign(window, { touched: e.target }), { once: true, capture: true }),
  )
  const cdp = await page.context().newCDPSession(page)
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', step?: number) =>
    cdp.send('Input.dispatchTouchEvent', {
      type,
      touchPoints: step === undefined ? [] : [{ x: x + (dx * step) / 12, y: y + (dy * step) / 12 }],
    })
  await touch('touchStart', 0)
  if (during) {
    await during(1) // and drawn before the first move, which tells a swipe from a scroll
    await page.waitForFunction(() => !(window as unknown as { touched: Element }).touched.isConnected)
  }
  for (let step = 1; step <= 12; step++) {
    await touch('touchMove', step)
    await during?.(step + 1)
  }
  await touch('touchEnd')
  await cdp.detach()
  return page.evaluate(() => (window as unknown as { touched: Element }).touched.isConnected)
}

/** A `drag` in the terminal: on a line the agent just drew, `rewritten` all the while, the output, wider
 *  than the page then, scrolled sideways by `from` before. */
async function swipe(
  page: Page,
  id: string,
  dx: number,
  { down = 0, rewritten, from = 0 }: { down?: number; rewritten?: boolean; from?: number } = {},
) {
  const more = from ? ', and those of theirs'.repeat(12) : ''
  await write(page, id, 0, more)
  const line = output(page).getByText('Reading the pages it links to, 0.1')
  await expect(line).toBeVisible()
  if (from) await output(page).evaluate((el, from) => (el.scrollLeft = from), from)
  return drag(page, line, dx, down, rewritten ? (n) => write(page, id, n, more) : undefined)
}

/** Its terminal, drawn at the page's width: the lines are no longer all drawn anew for that. */
async function terminal(page: Page) {
  const pick = page.getByRole('radio', { name: 'Terminal' })
  if (await pick.count()) await pick.click()
  await routeDrawn(output(page))
  await page.waitForTimeout(600) // a fitted pane is sized once its view has settled (250 ms)
}

test('terminal: a swipe right brings the list, the line under the finger as it was', async ({ browser }) => {
  const page = await open(browser, ALONE)
  await terminal(page)
  expect(await swipe(page, ALONE, 260)).toBe(true)
  await expect(list(page)).toHaveAttribute('aria-modal', 'true')
})

test('terminal: a swipe right brings the list though the agent at work rewrites the line under the finger', async ({ browser }) => {
  const page = await open(browser, ALONE)
  await terminal(page)
  expect(await swipe(page, ALONE, 260, { rewritten: true })).toBe(false)
  await expect(list(page)).toHaveAttribute('aria-modal', 'true')
})

test('terminal: a swipe to the conversation turns there though the line under the finger is rewritten', async ({ browser }) => {
  const page = await open(browser, BOTH)
  await terminal(page)
  expect(await swipe(page, BOTH, 260, { rewritten: true })).toBe(false)
  await expect(page.getByRole('radio', { name: 'Conversation' })).toBeChecked()
})

test('terminal: a scroll stays a scroll while the line under the finger is rewritten', async ({ browser }) => {
  const page = await open(browser, ALONE)
  await terminal(page)
  await add(
    page,
    ALONE,
    Array.from({ length: 80 }, (_, i) => `  page ${i}`),
  )
  await write(page, ALONE, 0)
  const top = () => output(page).evaluate((el) => el.scrollTop)
  await expect.poll(top).toBeGreaterThan(600)
  // Away from its end, where the output follows what is written and takes the first of a scroll back.
  await output(page).evaluate((el) => (el.scrollTop -= 200))
  const before = await top()
  await swipe(page, ALONE, 8, { down: 240, rewritten: true })
  expect(await top()).toBeLessThan(before - 100)
  await expect(list(page)).not.toHaveAttribute('aria-modal', 'true')
})

for (const [id, what] of [
  [ALONE, 'brings no list'],
  [BOTH, 'turns no page'],
] as const)
  test(`terminal: in output wider than the page a swipe scrolls it and ${what}, though its line is rewritten`, async ({ browser }) => {
    const page = await open(browser, id)
    await terminal(page)
    const left = () => output(page).evaluate((el) => el.scrollLeft)
    expect(await swipe(page, id, 200, { rewritten: true, from: 400 })).toBe(false)
    expect(await left()).toBeLessThan(350)
    await expect(list(page)).not.toHaveAttribute('aria-modal', 'true')
    if (id === BOTH) await expect(page.getByRole('radio', { name: 'Terminal' })).toBeChecked()
  })

test('conversation: a swipe right brings the list though the reply under the finger becomes a list', async ({ browser }) => {
  const page = await open(browser, BOTH)
  await page.getByRole('radio', { name: 'Conversation' }).click()
  await routeDrawn(page.getByRole('log', { name: 'Conversation' }))
  const say = (n: number) => reply(page, BOTH, `${n % 2 ? '- ' : ''}Reading the pages it links to`)
  await say(0)
  const on = page.getByRole('log', { name: 'Conversation' }).getByText('Reading the pages it links to')
  expect(await drag(page, on, 260, 0, say)).toBe(false)
  await expect(list(page)).toHaveAttribute('aria-modal', 'true')
})
