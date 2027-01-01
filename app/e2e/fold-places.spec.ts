// A foldable folded and unfolded with something open: nothing jumps or loses its place. What was read in a conversation and in
// a terminal, the list where it was scrolled to, what was typed and where its cursor stood, also with the keyboard up.
// Which sizes have tabs, and that nothing is drawn anew: `foldable.spec.ts`.
import { expect, test, type Browser, type CDPSession, type Locator, type Page } from '@playwright/test'
import { openDemo } from './demo'
import { messageBox } from './message-box'

type Size = readonly [width: number, height: number]
const FOLDED: Size = [411, 914]
const UNFOLDED: Size[] = [
  [832, 838], // the list beside the session
  [692, 717], // the list in its drawer
]

const open = (browser: Browser, path: string, [width, height]: Size) =>
  openDemo(browser, path, { viewport: { width, height }, screen: { width, height }, hasTouch: true, isMobile: true })
const session = (page: Page) => page.locator('[data-component="session"]')
const rows = (page: Page) => page.locator('[data-component="session list"] .overflow-y-auto').first()

/** The screen's size and, over it, the keyboard's height: Android's takes it from the window. */
const show = (cdp: CDPSession, [width, height]: Size, keyboard = 0) =>
  cdp.send('Emulation.setDeviceMetricsOverride', {
    width,
    height: height - keyboard,
    screenWidth: width,
    screenHeight: height,
    deviceScaleFactor: 1,
    mobile: true,
  })

/** From here on, each frame the shell is not as high as the window, or the page itself is scrolled. */
const watchShell = (page: Page) =>
  page.evaluate(() => {
    const wrong: string[] = []
    Object.assign(window, { wrong })
    const shell = document.querySelector('[data-component="session"]')!.closest<HTMLElement>('.fixed')!
    const look = () => {
      const { top, height } = shell.getBoundingClientRect()
      if (Math.abs(height - innerHeight) > 1 || top !== 0 || scrollY !== 0) wrong.push(`${top}+${height} in ${innerHeight}, ${scrollY}`)
      requestAnimationFrame(look)
    }
    look()
  })
const wrongShells = (page: Page) => page.evaluate(() => (window as unknown as { wrong: string[] }).wrong)

/** What stands first in a log's view: the words of its first paragraph that begins there, and how far down. */
const firstRead = (log: Locator) =>
  log.evaluate((el) => {
    const box = el.getBoundingClientRect()
    const all = [...el.querySelectorAll<HTMLElement>('p, li')].filter((p) => p.textContent.trim().length > 15)
    const first = all.find((p) => p.getBoundingClientRect().top >= box.top && p.getBoundingClientRect().top < box.bottom)
    return first?.textContent.trim() ?? ''
  })
const inView = (log: Locator, words: string) =>
  log.evaluate((el, words) => {
    const box = el.getBoundingClientRect()
    const its = [...el.querySelectorAll<HTMLElement>('p, li')].filter((p) => p.textContent.trim() === words)
    return its.some((p) => p.getBoundingClientRect().bottom > box.top && p.getBoundingClientRect().top < box.bottom)
  }, words)

for (const size of UNFOLDED) {
  const beside = size[0] >= 768

  test(`${size.join('x')}: what was read in a conversation is in view folded, and unfolded again`, async ({ browser }) => {
    const page = await open(browser, '?pins&sessions=60&long=120#/d/demo/s/plan-launch', size)
    const box = await messageBox(page, { prompt: false })
    await box.fill('A draft, half written')
    const log = page.getByRole('log', { name: 'Conversation' })
    await log.evaluate((el) => (el.scrollTop = el.scrollHeight / 2))
    await page.waitForTimeout(500)
    if (beside) await rows(page).evaluate((el) => (el.scrollTop = 900))
    await page.waitForTimeout(300)
    const list = beside ? await rows(page).evaluate((el) => el.scrollTop) : 0
    const words = await firstRead(log)
    expect(words).not.toBe('')
    await watchShell(page)
    const url = page.url()
    for (const to of [FOLDED, size, FOLDED, size]) {
      await page.setViewportSize({ width: to[0], height: to[1] })
      await expect(page.locator('[data-tab-id]')).toHaveCount(7)
      await page.waitForTimeout(600) // all that follows a turn
      expect(await inView(log, words), `${words} at ${to.join('x')}`).toBe(true)
      await expect(box).toHaveValue('A draft, half written')
      expect(page.url()).toBe(url)
    }
    if (beside) expect(await rows(page).evaluate((el) => el.scrollTop)).toBe(list)
    expect(await wrongShells(page)).toEqual([])
    await page.context().close()
  })

  test(`${size.join('x')}: folded and unfolded with the keyboard up, the box stays above it, with its cursor`, async ({ browser }) => {
    const page = await open(browser, '?pins&sessions=60#/d/demo/s/docs', size)
    const cdp = await page.context().newCDPSession(page)
    await expect(session(page)).toBeVisible()
    const box = page.getByPlaceholder('Message the agent')
    await box.fill('A draft, half written')
    await box.evaluate((el: HTMLTextAreaElement) => (el.focus(), el.setSelectionRange(7, 7)))
    await watchShell(page)
    for (const [to, keyboard] of [
      [size, 320],
      [FOLDED, 320],
      [size, 320],
      [FOLDED, 0],
      [size, 0],
    ] as const) {
      await show(cdp, to, keyboard)
      await expect(page.locator('[data-tab-id]')).toHaveCount(7)
      await expect.poll(() => box.evaluate((el) => Math.round(innerHeight - el.getBoundingClientRect().bottom))).toBeGreaterThanOrEqual(0)
      expect(await page.evaluate(() => innerHeight)).toBe(to[1] - keyboard)
      await expect(box).toBeFocused()
      await expect(box).toHaveValue('A draft, half written')
      expect(await box.evaluate((el: HTMLTextAreaElement) => [el.selectionStart, el.selectionEnd])).toEqual([7, 7])
    }
    expect(await wrongShells(page)).toEqual([])
    await page.context().close()
  })

  test(`${size.join('x')}: the list is there when it is opened at once after folding, and where it was after that`, async ({ browser }) => {
    const page = await open(browser, '?pins&sessions=60#/d/demo/s/docs', size)
    await expect(page.locator('[data-tab-id]')).toHaveCount(7)
    if (beside) await rows(page).evaluate((el) => (el.scrollTop = 900))
    await page.waitForTimeout(300)
    const was = beside ? await rows(page).evaluate((el) => el.scrollTop) : 0
    await page.setViewportSize({ width: FOLDED[0], height: FOLDED[1] })
    await page.getByRole('button', { name: /^Show sessions/ }).tap()
    const drawer = page.getByRole('dialog', { name: 'Sessions' })
    await expect(drawer).toBeInViewport()
    await expect(drawer.locator('[data-tab-id="demo/web-app"]')).toBeVisible()
    await expect(drawer.locator('[data-row]').filter({ visible: true }).first()).toBeVisible()
    if (beside) await expect.poll(() => rows(page).evaluate((el) => el.scrollTop)).toBe(was)
    else await expect(drawer.locator('[data-row="demo/docs"]').first()).toBeInViewport() // never shown before: at the open session
    await page.setViewportSize({ width: size[0], height: size[1] })
    await expect(page.locator('[data-tab-id]')).toHaveCount(7)
    if (beside) await expect.poll(() => rows(page).evaluate((el) => el.scrollTop)).toBe(was)
    await expect(session(page)).toBeVisible()
    await page.context().close()
  })
}

// Folded, the list beside the session is put away until its drawer opens: with it nothing the reader had under their hands.
test('832x838: the row of chips stays where it was scrolled to, folded and unfolded', async ({ browser }) => {
  const page = await open(browser, '?pins&sessions=60#/d/demo/s/docs', UNFOLDED[0]!)
  await expect(page.locator('[data-tab-id]')).toHaveCount(7)
  const chips = page.locator('[data-component="session list"] nav[aria-label="Show"] [data-scroll-row]')
  const place = () => chips.evaluate((el) => Math.round(el.scrollLeft))
  await chips.evaluate((el) => (el.scrollLeft = 300)) // past the current one; not to the end, which comes sooner in a wider row
  await page.waitForTimeout(300)
  expect(await place()).toBe(300)
  await page.setViewportSize({ width: FOLDED[0], height: FOLDED[1] })
  await page.waitForTimeout(600)
  await page.setViewportSize({ width: 832, height: 838 })
  await expect(page.locator('nav[aria-label="Pinned sessions"]')).toBeVisible()
  await page.waitForTimeout(600)
  expect(await place()).toBe(300)
  await page.context().close()
})

test('832x838: a dialog opened from a row stays, with what is typed in it', async ({ browser }) => {
  const page = await open(browser, '?pins&sessions=60#/d/demo/s/docs', UNFOLDED[0]!)
  await expect(page.locator('[data-tab-id]')).toHaveCount(7)
  const row = page.locator('[data-component="session list"] [data-row="demo/docs"]').first()
  await row.scrollIntoViewIfNeeded()
  await row.locator('[data-row-link]').click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Rename' }).tap()
  const name = page.getByRole('dialog', { name: /Rename/ }).getByRole('textbox')
  await name.fill('docs, half na')
  for (const [width, height] of [FOLDED, UNFOLDED[0]!]) {
    await page.setViewportSize({ width, height })
    await page.waitForTimeout(600)
    await expect(name).toBeVisible()
    await expect(name).toHaveValue('docs, half na')
  }
  await page.context().close()
})
