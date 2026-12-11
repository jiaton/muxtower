// The list header's first row, on the demo's made-up hub: where the sidebar is not docked (a phone, a tablet)
// the panel-left, the title, then Inbox and Daemons one tap away, List options and New session, every icon
// control one size (the pointer's), one gap apart, the Inbox with no count; docked, the sidebar has the links
// and the header does not. At 360 px the header still fits, only a long title cut.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { DEMO } from './demo'
import { settled } from './settled'

async function start(browser: Browser, width: number, height: number, touch = false, path = '#/') {
  const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch, isMobile: touch })
  const page = await context.newPage()
  await page.goto(`${DEMO}${path}`)
  await expect(page.getByPlaceholder('Search sessions').first()).toBeVisible({ timeout: 20_000 }) // a cold dev server's first page
  return page
}

const header = (page: Page) => page.locator('[data-component="session list"]').first().locator('> :first-child')
const inbox = (page: Page) => header(page).getByRole('link', { name: /^Inbox/ })
const daemons = (page: Page) => header(page).getByRole('link', { name: /^Daemons/ })

/** The header's first row: its icon controls (`HeaderButton`), left to right. */
const controls = (page: Page) => header(page).locator('> :first-child [data-header-control]')

for (const width of [360, 390, 430]) {
  test(`phone ${width}: one row of equal 40 px icon controls, equal gaps, "All sessions" and its count in full`, async ({ browser }) => {
    const page = await start(browser, width, 800, true)
    await settled(page)
    const names = await controls(page).evaluateAll((els) => els.map((el) => el.getAttribute('aria-label')))
    expect(names.map((n) => n?.replace(/ \(.*\)$/, ''))).toEqual(['Show the sidebar', 'Inbox', 'Daemons', 'List options', 'New session'])
    await expect(header(page).getByRole('radiogroup', { name: 'Layout' })).toHaveCount(0) // the switch is the sidebar's
    const boxes = await controls(page).evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect()
        const glyph = el.querySelector('svg')!.getBoundingClientRect()
        return { x: r.x, y: r.y, w: r.width, h: r.height, glyph: [glyph.width, glyph.height] }
      }),
    )
    for (const b of boxes) {
      expect(b.w).toBe(40)
      expect(b.h).toBe(40)
      expect(b.glyph).toEqual([20, 20])
      expect(b.y).toBe(boxes[0].y) // one row
      expect(b.x).toBeGreaterThanOrEqual(0)
      expect(b.x + b.w).toBeLessThanOrEqual(width)
    }
    // The actions (all but the panel-left, which the title follows) one gap apart.
    const gaps = boxes.slice(2).map((b, i) => Math.round((b.x - (boxes[i + 1].x + boxes[i + 1].w)) * 10) / 10)
    expect(new Set(gaps).size).toBe(1)
    // The title and the count in full, between the panel-left and the Inbox.
    const h1 = header(page).getByRole('heading', { level: 1 })
    await expect(h1).toHaveText('All sessions')
    expect(await h1.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
    const subtitle = h1.locator('xpath=../following-sibling::div[1]')
    await expect(subtitle).toHaveText(/^\d+ sessions?$/)
    expect(await subtitle.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
    const title = (await h1.boundingBox())!
    expect(title.x).toBeGreaterThanOrEqual(boxes[0].x + boxes[0].w)
    expect(title.x + title.width).toBeLessThanOrEqual(boxes[1].x)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}

test('mouse 600: the same row at 32 px, a 16 px glyph', async ({ browser }) => {
  const page = await start(browser, 600, 800)
  await settled(page)
  const boxes = await controls(page).evaluateAll((els) =>
    els.map((el) => [
      el.getBoundingClientRect().width,
      el.getBoundingClientRect().height,
      el.querySelector('svg')!.getBoundingClientRect().width,
    ]),
  )
  expect(boxes).toHaveLength(5)
  for (const b of boxes) expect(b).toEqual([32, 32, 16])
})

test('phone 390: Inbox and Daemons in the list header, the Inbox with no count here or in the sidebar', async ({ browser }) => {
  const page = await start(browser, 390, 844, true)
  await expect(inbox(page)).toBeVisible()
  await expect(daemons(page)).toBeVisible()
  await expect(inbox(page)).toHaveAccessibleName('Inbox') // the demo has open items: still no count
  await expect(inbox(page).locator('[data-component="corner mark"]')).toHaveCount(0)
  await expect(daemons(page)).toHaveAccessibleName('Daemons') // the demo's daemons are well: no dot
  await expect(daemons(page).locator('[data-component="corner mark"]')).toHaveCount(0)

  await page.getByRole('button', { name: /^Show the sidebar/ }).click()
  const entry = page.getByRole('dialog', { name: 'Navigation' }).getByRole('link', { name: /^Inbox/ })
  await expect(entry).toBeInViewport()
  await expect(entry).toHaveText('Inbox')
  await page.keyboard.press('Escape')
  await expect(page.locator('[aria-modal="true"]')).toHaveCount(0)

  await inbox(page).click()
  const sheet = page.getByRole('dialog', { name: 'Inbox' })
  await expect(sheet).toBeVisible()
  await expect(sheet.getByText('Across projects', { exact: true })).toBeVisible() // its own subtitle has no count either
})

test('tablet 900: no layout switch in the list header; the sidebar the panel-left opens has it', async ({ browser }) => {
  const page = await start(browser, 900, 800, true)
  await expect(header(page).getByRole('radiogroup', { name: 'Layout' })).toHaveCount(0)
  await header(page)
    .getByRole('button', { name: /^Show the sidebar/ })
    .click()
  const drawer = page.getByRole('dialog', { name: 'Navigation' })
  await expect(drawer).toBeInViewport()
  const layouts = drawer.getByRole('radiogroup', { name: 'Layout' })
  await expect(layouts).toBeVisible()
  await expect(layouts.getByRole('radio')).toHaveCount(2)
  await expect(layouts.getByRole('radio', { name: 'List and session', exact: true })).toHaveAttribute('aria-checked', 'true')
})

test('phone 390: the links go to the Inbox and the Daemons page', async ({ browser }) => {
  const page = await start(browser, 390, 844, true)
  await expect(inbox(page)).toHaveAttribute('href', /#\/inbox$/)
  await expect(daemons(page)).toHaveAttribute('href', /#\/daemons$/)
  await inbox(page).click()
  await expect(page.getByRole('dialog', { name: 'Inbox' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Inbox' })).toHaveCount(0)
  await daemons(page).click()
  await expect(page.getByRole('heading', { name: 'Daemons', level: 1 })).toBeVisible()
  expect(page.url()).toMatch(/#\/daemons$/)
})

test('tablet 900: the Inbox link is marked while the Inbox is open beside the list', async ({ browser }) => {
  const page = await start(browser, 900, 800, false, '#/inbox')
  await expect(page.locator('[data-component="inbox"]')).toBeVisible()
  await expect(inbox(page)).toHaveAttribute('aria-current', 'page')
  await expect(daemons(page)).not.toHaveAttribute('aria-current', 'page')
})

test('desktop 1440: with the sidebar docked, the header has no Inbox or Daemons link', async ({ browser }) => {
  const page = await start(browser, 1440, 900)
  await expect(page.getByRole('complementary', { name: 'Navigation' })).toBeVisible()
  await expect(header(page).getByRole('button', { name: 'New session' })).toBeVisible()
  await expect(inbox(page)).toHaveCount(0)
  await expect(daemons(page)).toHaveCount(0)
})

test('phone 360: the header fits, nothing overflows, a long title is cut', async ({ browser }) => {
  const folder = `/home/me/${'a-very-long-folder-name-'.repeat(4)}end`
  const page = await start(browser, 360, 800, true, `#/?folder=${encodeURIComponent(folder)}`)
  await expect(inbox(page)).toBeVisible()
  const h1 = header(page).getByRole('heading', { level: 1 })
  await expect(h1).toBeVisible()
  expect(await h1.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true) // cut with an ellipsis, not wrapped
  for (const control of [
    inbox(page),
    daemons(page),
    header(page).getByRole('button', { name: 'New session' }),
    header(page).getByRole('button', { name: /^Show the sidebar/ }),
  ]) {
    const box = (await control.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(0)
    expect(box.x + box.width).toBeLessThanOrEqual(360)
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  expect(await header(page).evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
})
