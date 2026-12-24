import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'
import { messageBox } from './message-box'

/*
 * The app's shell stays inside what the screen shows (`lib/use-app-viewport.ts`). On iOS the keyboard shortens the
 * visual viewport alone, and may move it, which no browser here does, so the page is given one that the test moves
 * (`standIn`). On Android it shortens the window (`interactive-widget=resizes-content`).
 */
test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, reducedMotion: 'reduce' })

interface Shown {
  height: number
  offsetTop: number
}
type Moved = { visualViewport: Shown & EventTarget }

const move = (page: Page, shown: Shown) =>
  page.evaluate((to) => {
    const { visualViewport } = window as unknown as Moved
    Object.assign(visualViewport, to)
    visualViewport.dispatchEvent(new Event('resize'))
  }, shown)

const standIn = (page: Page) =>
  page.addInitScript(() => {
    const shown = Object.assign(new EventTarget(), { width: 390, height: 844, offsetTop: 0, offsetLeft: 0, scale: 1 })
    Object.defineProperty(window, 'visualViewport', { value: shown, configurable: true })
  })

test('the header and the message box stay in sight as the iOS keyboard comes and goes', async ({ page }) => {
  await standIn(page)
  await openDemo(page, '#/d/demo/s/plan-launch')
  const box = await messageBox(page, { prompt: false })
  const header = page.locator('header').filter({ visible: true }).first()
  const inside = async ({ height, offsetTop }: Shown) => {
    const [first, last] = [(await header.boundingBox())!, (await box.boundingBox())!]
    return first.y >= offsetTop && last.y > first.y && last.y + last.height <= offsetTop + height
  }
  const whole = { height: 844, offsetTop: 0 }
  await expect.poll(() => inside(whole)).toBe(true)
  const before = (await box.boundingBox())!

  for (const offsetTop of [334, 0]) {
    const open = { height: 510, offsetTop }
    await move(page, open)
    await expect.poll(() => inside(open)).toBe(true)
    await box.pressSequentially('@')
    const list = page.getByRole('listbox').first()
    await expect
      .poll(async () => {
        const shown = await list.boundingBox()
        return shown && shown.y >= offsetTop && shown.y + shown.height <= offsetTop + open.height
      })
      .toBe(true)
    await box.fill('')
    await move(page, whole)
    await expect.poll(async () => (await box.boundingBox())!.y).toBe(before.y)
  }
})

for (const zoom of [1, 2])
  test(`the message box stays above the Android keyboard, the page zoomed ${zoom} times`, async ({ page }) => {
    await openDemo(page, '#/d/demo/s/plan-launch')
    const box = await messageBox(page, { prompt: false })
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Emulation.setPageScaleFactor', { pageScaleFactor: zoom })
    await expect.poll(() => page.evaluate(() => window.visualViewport!.scale)).toBeCloseTo(zoom, 1)
    const bottom = () => box.evaluate((e) => Math.round(e.getBoundingClientRect().bottom))
    const before = await bottom()
    await box.focus()
    await page.setViewportSize({ width: 390, height: 510 })
    await expect.poll(bottom).toBeLessThanOrEqual(510)
    expect(await box.evaluate((e) => e.getBoundingClientRect().top)).toBeGreaterThan(0)
    await page.setViewportSize({ width: 390, height: 844 })
    await expect.poll(bottom).toBe(before)
  })

test('the page itself does not scroll, and the browser bars have the color of the page', async ({ page }) => {
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme })
    await openDemo(page)
    const seen = await page.evaluate(() => {
      window.scrollTo(0, 500)
      const paint = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!
      const rgb = (color: string) => {
        paint.fillStyle = color
        paint.fillRect(0, 0, 1, 1)
        return [...paint.getImageData(0, 0, 1, 1).data]
      }
      const bar = [...document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')].find((m) => matchMedia(m.media).matches)!
      return { scrolled: window.scrollY, bar: rgb(bar.content), page: rgb(getComputedStyle(document.body).backgroundColor) }
    })
    expect(seen.scrolled).toBe(0)
    expect(seen.bar).toEqual(seen.page)
  }
})
