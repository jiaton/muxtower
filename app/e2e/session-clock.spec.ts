import { expect, type Page } from '@playwright/test'
import { openDemo, test } from './demo'

const bar = (page: Page) => page.locator('[data-component="session header"]')
const CLOCK = /^Next run/

type Fields = Record<string, unknown>
const LONG: Fields = {
  name: 'Checkout rework: move the address book behind the new form',
  team_role: 'frontend reviewer',
  project: 'acme/web-app',
}
const ASKING: Fields = { state: 'needs_permission', needs_attention: true, needs_you: true }
const WORKING: Fields = { state: 'busy', needs_attention: false, needs_you: false, pending: null }

const mark = (page: Page, fields: Fields) =>
  page.evaluate(
    (f) => (window as unknown as { muxtowerClip: { mark: (id: string, f: unknown) => void } }).muxtowerClip.mark('laptop~shop-api-ui', f),
    fields,
  )

/** By where a tap lands: how far from its middle each of the two is hit, whether that stays in the bar, and which
 *  controls of the bar are not hit at their middle or just inside their edges. */
const landing = (page: Page) =>
  bar(page).evaluate((header) => {
    const box = header.getBoundingClientRect()
    const controls = [...header.querySelectorAll<HTMLElement>('button, a')].filter((el) => el.getBoundingClientRect().height)
    const lands = (el: Element, x: number, y: number) => el.contains(document.elementFromPoint(x, y))
    const area = (named: (name: string) => boolean) => {
      const el = controls.find((c) => named(c.getAttribute('aria-label') ?? ''))!
      const r = el.getBoundingClientRect()
      const [x, y] = [r.x + r.width / 2, r.y + r.height / 2]
      const reach = (dx: number, dy: number) => {
        let n = 0
        while (n < 120 && lands(el, x + dx * (n + 0.5), y + dy * (n + 0.5))) n++
        return n
      }
      const [up, down, left, right] = [reach(0, -1), reach(0, 1), reach(-1, 0), reach(1, 0)]
      // Its four corners too: nothing beside it cuts one off.
      const corners = [
        [x - left + 1, y - up + 1],
        [x + right - 1, y - up + 1],
        [x - left + 1, y + down - 1],
        [x + right - 1, y + down - 1],
      ].every(([px, py]) => lands(el, px!, py!))
      return { high: up + down, wide: left + right, corners, inBar: y - up >= box.top && y + down <= box.bottom }
    }
    const covered = controls.filter((el) => {
      const r = el.getBoundingClientRect()
      const [cx, cy] = [r.x + r.width / 2, r.y + r.height / 2]
      return ![
        [cx, cy],
        [r.left + 1, cy],
        [r.right - 1, cy],
        [cx, r.top + 1],
        [cx, r.bottom - 1],
      ].every(([px, py]) => lands(el, px!, py!))
    })
    return {
      clock: area((n) => n.startsWith('Next run')),
      info: area((n) => n === 'Session details'),
      covered: covered.map((el) => el.outerHTML.slice(0, 80)),
    }
  })

const FULL = { corners: true, inBar: true }

for (const width of [360, 412, 832])
  test(`the clock and the ⓘ are each a whole touch target at ${width} px, neither over the other`, async ({ browser }) => {
    const viewport = { width, height: 838 }
    const page = await openDemo(browser, '?clip#/d/demo/s/laptop~shop-api-ui', {
      viewport,
      screen: viewport,
      hasTouch: true,
      isMobile: true,
    })
    await expect(page.getByRole('button', { name: CLOCK })).toBeVisible()
    for (const text of ['100%', '130%']) {
      await page.addStyleTag({ content: `html { font-size: ${text} }` })
      for (const fields of [
        { name: 'ci', team_role: null, project: null, ...WORKING },
        { ...LONG, ...ASKING },
        { ...LONG, ...WORKING },
      ]) {
        await mark(page, fields)
        await expect(bar(page).locator('h1')).toHaveText(fields.name as string)
        // A phone's large text leaves no room for the clock beside even a few letters of the name: no clock then.
        if (width < 640 && text === '130%') {
          await expect(page.getByRole('button', { name: CLOCK })).toBeHidden()
          const cut = await bar(page)
            .locator('h1')
            .evaluate((el) => el.clientWidth < 80 && el.scrollWidth > el.clientWidth)
          expect(cut).toBe(false) // the line is the name's again
          continue
        }
        await expect.poll(async () => landing(page)).toMatchObject({ clock: FULL, info: FULL, covered: [] })
        const { clock, info } = await landing(page)
        for (const size of [clock.high, clock.wide, info.high, info.wide]) expect(size).toBeGreaterThanOrEqual(40)
      }
    }
  })

/** Its two timers, paused in the sheet: no clock any more. */
async function pauseAll(page: Page) {
  await page.getByRole('button', { name: CLOCK }).click()
  const sheet = page.getByRole('dialog', { name: 'Triggers' })
  for (const name of ['check-ci', 'look-at-deploy']) {
    const block = sheet.locator(`[data-trigger="${name}"]`)
    await block.getByRole('button', { name: 'Pause' }).click()
    await expect(block.getByRole('button', { name: 'Resume' })).toBeVisible()
  }
  await page.keyboard.press('Escape')
  await expect(sheet).toBeHidden()
}

test('at 412 px the clock takes nothing from the role and the project, and leaves a long name a readable piece', async ({ browser }) => {
  const viewport = { width: 412, height: 915 }
  const page = await openDemo(browser, '?clip#/d/demo/s/laptop~shop-api-ui', { viewport, screen: viewport, hasTouch: true, isMobile: true })
  await mark(page, { ...LONG, ...ASKING })
  await expect(bar(page)).toContainText('Needs approval')
  const widths = () =>
    bar(page).evaluate((header) => {
      const wide = (selector: string) => Math.round(header.querySelector(selector)!.getBoundingClientRect().width)
      return { role: wide('[data-tag="role"]'), project: wide('[data-tag="project"]'), name: wide('h1') }
    })
  await expect(page.getByRole('button', { name: CLOCK })).toBeVisible()
  const withClock = await widths()
  await pauseAll(page)
  await expect(page.getByRole('button', { name: CLOCK })).toHaveCount(0)
  const without = await widths()
  expect({ role: withClock.role, project: withClock.project }).toEqual({ role: without.role, project: without.project })
  expect(withClock.name).toBeGreaterThanOrEqual(96) // about a dozen letters
  // The role gives way before the project, which keeps about 8 letters; beside the longest state about 4.
  const letters = (key: string) =>
    bar(page)
      .locator(`[data-tag="${key}"]`)
      .evaluate((el) => {
        const text = el.querySelector('.truncate') ?? el
        return Math.floor((text.textContent!.length * text.clientWidth) / text.scrollWidth)
      })
  await mark(page, { ...LONG, ...WORKING })
  await expect(bar(page)).toContainText('Working')
  expect(await letters('project')).toBeGreaterThanOrEqual(8)
  await mark(page, { ...LONG, ...ASKING })
  await expect(bar(page)).toContainText('Needs approval')
  expect(await letters('project')).toBeGreaterThanOrEqual(4)
})

/** What a session's sheet says, line by line. */
const blocks = (page: Page) =>
  page
    .getByRole('dialog', { name: 'Triggers' })
    .locator('[data-trigger]')
    .evaluateAll((els) => els.map((el) => el.textContent))

for (const width of [412, 832, 1440])
  test(`the sheet from the clock and from the row’s menu is one and the same at ${width} px, by keyboard`, async ({ browser }) => {
    const viewport = { width, height: 900 }
    const page = await openDemo(browser, '#/d/demo/s/laptop~shop-api-ui', { viewport, screen: viewport })
    const clock = page.getByRole('button', { name: CLOCK })
    await expect(clock).toHaveText(width < 640 ? /^\d+ min$/ : /^\d+ min· 2$/)
    await clock.focus()
    await page.keyboard.press('Enter')
    const sheet = page.getByRole('dialog', { name: 'Triggers' })
    await expect(sheet.locator('[data-trigger]')).toHaveCount(2)
    const fromClock = await blocks(page)
    await page.keyboard.press('Escape')
    await expect(sheet).toBeHidden()
    await expect(clock).toBeFocused()
    if (width < 768) await page.getByRole('button', { name: /^Show sessions/ }).click()
    const row = page.locator('[data-component="session list"] [data-row="demo/laptop~shop-api-ui"] [data-row-link]').first()
    await row.press('.') // the row's menu by its key
    await page.getByRole('menuitem', { name: 'Triggers · 2' }).press('Enter')
    await expect(sheet.locator('[data-trigger]')).toHaveCount(2)
    expect(await blocks(page)).toEqual(fromClock)
    await sheet.getByRole('button', { name: 'New' }).press('Enter')
    const form = page.getByRole('dialog', { name: 'New trigger' })
    await expect(form.getByRole('combobox', { name: 'Session' })).toHaveValue('laptop~shop-api-ui')
    await page.keyboard.press('Escape')
    await expect(form).toBeHidden()
    await expect(sheet).toBeVisible() // back where New was pressed
  })

test('a finger drawn along the title bar from the clock goes to the next tab, and opens nothing', async ({ browser }) => {
  const viewport = { width: 412, height: 915 }
  const page = await openDemo(browser, '?pins#/d/demo/s/laptop~shop-api-ui', { viewport, screen: viewport, hasTouch: true, isMobile: true })
  const box = (await page.getByRole('button', { name: CLOCK }).boundingBox())!
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2]
  const cdp = await page.context().newCDPSession(page)
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', at?: number) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: at === undefined ? [] : [{ x: at, y }] })
  await touch('touchStart', x)
  for (let i = 1; i <= 8; i++) await touch('touchMove', x - i * 20)
  await touch('touchEnd')
  await expect.poll(() => page.evaluate(() => location.hash)).not.toContain('shop-api-ui')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('a timer’s runs in the conversation, one asked for with Run now: its name, their numbers, and how they ended', async ({ browser }) => {
  const page = await openDemo(browser, '#/d/demo/s/laptop~shop-api-ui', { viewport: { width: 1440, height: 900 } })
  const conversation = page.getByRole('radio', { name: 'Conversation' })
  if (await conversation.count()) await conversation.click()
  await expect(page.getByRole('button', { name: 'check-ci · runs 37–38' })).toHaveText(/check-ci · runs 37–38nothing new ×2/)
})
