// The open session listed late (its hub was slow, it was hidden until now): its row comes into view on an untouched
// list, and never moves one the reader used since it was opened, its scrollbar dragged with the mouse included.
import { expect, test, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

// Playwright hides the scrollbars of a headless browser: here one is dragged.
test.use({ launchOptions: { ignoreDefaultArgs: ['--hide-scrollbars'] } })

const LATE = 'web-app'
const row = (page: Page) => page.locator(`[data-component="session list"] [data-row="demo/${LATE}"]`)
const scroller = (page: Page) => page.locator('[data-component="session list"] .overflow-y-auto').first()
const top = (page: Page) => scroller(page).evaluate((el) => el.scrollTop)
const settled = (page: Page) => page.waitForTimeout(700) // past a row's slide

/** Hidden or shown again as from another of the reader's devices: nothing on this page is used for it. */
const hide = (page: Page, hidden: boolean) =>
  page.evaluate(
    ([id, h]) =>
      fetch(`https://daemon.demo.invalid/v1/sessions/${id}/hide`, {
        method: 'POST',
        headers: { Authorization: 'Bearer demo', 'Content-Type': 'application/json' },
        body: JSON.stringify({ hidden: h }),
      }).then((r) => {
        if (!r.ok) throw new Error(`hide: ${r.status}`)
      }),
    [LATE, hidden] as const,
  )

/** A long list, scrolled to its end, and a session open that it does not have. */
async function openUnlisted(page: Page) {
  await page.setViewportSize({ width: 1440, height: 900 })
  await openDemo(page, '?sessions=60#/d/demo/s/docs')
  await hide(page, true)
  await expect(row(page)).toHaveCount(0)
  await scroller(page).evaluate((el) => (el.scrollTop = el.scrollHeight))
  await page.evaluate((id) => (location.hash = `#/d/demo/s/${id}`), LATE)
  await routeDrawn(page.getByRole('heading', { level: 1 }).last())
  await settled(page)
  expect(await top(page)).toBeGreaterThan(1000)
}

async function listed(page: Page) {
  await hide(page, false)
  await expect(row(page)).toHaveCount(1)
  await settled(page)
}

test('an untouched list goes to the open session once it is listed', async ({ page }) => {
  await openUnlisted(page)
  await expect(row(page)).toHaveCount(0)
  await listed(page)
  await expect(row(page)).toBeInViewport({ ratio: 1 })
})

/** The reader's own place: what stands in the middle of the view, and where. */
const place = (page: Page) =>
  scroller(page).evaluate((box) => {
    const view = box.getBoundingClientRect()
    const at = [...box.querySelectorAll<HTMLElement>('[data-row]')].find((r) => r.getBoundingClientRect().top > view.top + view.height / 2)!
    return { row: at.dataset.row!, top: Math.round(at.getBoundingClientRect().top) }
  })

for (const [how, use] of [
  [
    'the wheel',
    async (page: Page) => {
      await scroller(page).hover()
      await page.mouse.wheel(0, -300)
    },
  ],
  [
    'its scrollbar dragged',
    async (page: Page) => {
      const bar = await scroller(page).evaluate((el) => {
        const { right, bottom } = el.getBoundingClientRect()
        const width = el.offsetWidth - el.clientWidth
        return { width, x: right - width / 2, y: bottom - 25 } // on its thumb: the list is at its end
      })
      expect(bar.width).toBeGreaterThan(0) // else nothing here is a scrollbar
      // What the list goes by: the press and its end, both heard on the box that scrolls.
      const heard = await scroller(page).evaluateHandle((el) => {
        const all: string[] = []
        for (const type of ['pointerdown', 'pointerup']) addEventListener(type, (e) => all.push(`${type} ${e.target === el}`), true)
        return all
      })
      await page.mouse.move(bar.x, bar.y)
      await page.mouse.down()
      await page.mouse.move(bar.x, bar.y - 60, { steps: 5 })
      await page.mouse.up()
      expect(await heard.jsonValue()).toEqual(['pointerdown true', 'pointerup true'])
    },
  ],
] as const) {
  test(`a list used with ${how} stays where it is when the open session is listed late`, async ({ page }) => {
    await openUnlisted(page)
    const end = await top(page)
    await use(page)
    await settled(page)
    expect(await top(page)).toBeLessThan(end - 100) // it did scroll
    const before = await place(page)
    await listed(page)
    await expect(row(page)).not.toBeInViewport()
    expect(await place(page)).toEqual(before)
  })
}
