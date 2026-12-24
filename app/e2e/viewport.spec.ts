import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'
import { messageBox } from './message-box'

/*
 * The app's shell stays inside what the screen shows (`lib/use-app-viewport.ts`). On iOS the keyboard shortens and
 * moves the visual viewport alone, which no browser here does, so the page is given one that the test moves.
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

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    const shown = Object.assign(new EventTarget(), { width: 390, height: 844, offsetTop: 0, offsetLeft: 0, scale: 1 })
    Object.defineProperty(window, 'visualViewport', { value: shown, configurable: true })
  })
})

test('the header and the message box stay in sight as the iOS keyboard comes and goes', async ({ page }) => {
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

  const open = { height: 510, offsetTop: 334 }
  await move(page, open)
  await expect.poll(() => inside(open)).toBe(true)

  await move(page, whole)
  await expect.poll(async () => (await box.boundingBox())!.y).toBe(before.y)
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
