import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'
import { settled } from './settled'

test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2, reducedMotion: 'reduce' })

async function openPicture(page: Page) {
  await openDemo(page, '#/d/demo/s/web-app')
  await page.getByRole('radio', { name: /^Conversation/ }).click()
  await page.getByRole('img', { name: 'billing-vat.png' }).click()
  const picture = page.getByTestId('image-stage').locator('img')
  await picture.evaluate((img: HTMLImageElement) => img.decode())
  await settled(page)
  return picture
}

test('a pinch follows its midpoint, then the remaining finger pans without changing slides', async ({ page }) => {
  const picture = await openPicture(page)
  const before = (await picture.boundingBox())!
  const center = Math.round(before.x + before.width / 2)
  const y = Math.round(before.y + before.height / 2)
  const cdp = await page.context().newCDPSession(page)
  const finger = (id: number, x: number) => ({ id, x: center + x, y })
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', ...touchPoints: ReturnType<typeof finger>[]) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints })

  // Keep the same image point under the fingers as they spread and move right.
  await touch('touchStart', finger(1, -65), finger(2, 35))
  await touch('touchMove', finger(1, -105), finger(2, 95))
  const focal = center - 15 - before.x
  const check = (offset: number) =>
    expect
      .poll(async () => {
        const box = await picture.boundingBox()
        if (!box) return Infinity
        return Math.max(Math.abs(box.width - 2 * before.width), Math.abs(box.x + 2 * focal - (center + offset)))
      })
      .toBeLessThan(2)
  await check(-5)
  // End only the right contact. The left one still belongs to this gesture.
  await touch('touchEnd', finger(2, 95))
  await touch('touchMove', finger(1, -35))
  await touch('touchEnd')
  await check(65)
  expect(await page.evaluate(() => window.visualViewport?.scale)).toBe(1)
})

test('a finger held on the picture saves it, and lifting that finger does nothing more', async ({ page }) => {
  const picture = await openPicture(page)
  const cdp = await page.context().newCDPSession(page)
  const { x, y, width, height } = (await picture.boundingBox())!
  const at = { x: Math.round(x + width / 2), y: Math.round(y + height / 2) }
  const down = () => cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [at] })
  const up = () => cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  const menu = page.getByRole('menu')
  const size = async () => Math.round((await picture.boundingBox())!.width)
  await page.evaluate(() => {
    const seen: string[] = ((window as unknown as { seen: string[] }).seen = [])
    window.addEventListener('click', () => seen.push('click'), true)
    window.addEventListener('contextmenu', (e) => setTimeout(() => e.defaultPrevented || seen.push('browser menu')), true)
  })

  await down()
  await expect(menu).toBeVisible()
  await page.waitForFunction((from) => performance.now() - from > 700, await page.evaluate(() => performance.now())) // past the browser's own long press
  await up()
  await settled(page)
  await expect(menu).toBeVisible()
  expect(await page.evaluate(() => (window as unknown as { seen: string[] }).seen)).toEqual([])

  const downloading = page.waitForEvent('download')
  await menu.getByRole('menuitem', { name: 'Save image' }).tap()
  const download = await downloading
  expect(download.suggestedFilename()).toBe('billing-vat.png')
  const shown = await picture.evaluate(async (img: HTMLImageElement) => [...new Uint8Array(await (await fetch(img.src)).arrayBuffer())])
  expect([...(await readFile(await download.path()))]).toEqual(shown)
  await expect(menu).toHaveCount(0)

  // The next gesture is a new one: a double tap zooms in, a hold there keeps the zoom, a tap outside closes the menu alone.
  await down()
  await up()
  await down()
  await up()
  await expect.poll(size).toBeGreaterThan(width * 1.5)
  const zoomed = await size()
  await down()
  await expect(menu).toBeVisible()
  await up()
  await page.touchscreen.tap(195, 60)
  await expect(menu).toHaveCount(0)
  await expect(picture).toBeVisible()
  expect(await size()).toBe(zoomed)
})

test.describe('with a mouse', () => {
  // One device pixel a CSS pixel: Playwright's wheel counts in the former.
  test.use({ viewport: { width: 1280, height: 800 }, isMobile: false, deviceScaleFactor: 1 })

  test('the wheel zooms at the cursor, up to a limit and back, and not behind the save menu', async ({ page }) => {
    const picture = await openPicture(page)
    await expect(page.getByText('2 / 3')).toBeVisible()
    const whole = (await picture.boundingBox())!
    const at = { x: Math.round(whole.x + whole.width * 0.3), y: Math.round(whole.y + whole.height * 0.4) }
    const box = async () => (await picture.boundingBox())!
    const width = async () => (await box()).width
    await page.mouse.move(at.x, at.y)

    // Smaller than the stage it stays in the middle. From 3 notches on it covers it, and the point under the cursor stays.
    for (let i = 0; i < 3; i++) await page.mouse.wheel(0, -100)
    await expect.poll(width).toBeGreaterThan(whole.width * 2)
    const near = await box()
    const [x, y] = [(at.x - near.x) / near.width, (at.y - near.y) / near.height]
    await page.mouse.wheel(0, -100)
    await expect.poll(width).toBeGreaterThan(near.width * 1.2)
    const far = await box()
    expect(Math.abs(far.x + far.width * x - at.x)).toBeLessThan(1)
    expect(Math.abs(far.y + far.height * y - at.y)).toBeLessThan(1)
    await page.mouse.wheel(0, -5000)
    await expect.poll(async () => (await width()) / whole.width).toBeCloseTo(5, 1)

    // A drag pans it, and the arrow keys still turn the pictures.
    await page.mouse.down()
    await page.mouse.move(at.x - 60, at.y, { steps: 3 })
    await page.mouse.up()
    expect((await width()) / whole.width).toBeCloseTo(5, 1)
    await page.mouse.wheel(0, 5000)
    await expect.poll(box).toEqual(whole)

    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [at] })
    await expect(page.getByRole('menu')).toBeVisible()
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
    await page.mouse.wheel(0, -300)
    await settled(page)
    expect(await box()).toEqual(whole)
    await page.keyboard.press('Escape')
    await expect(page.getByRole('menu')).toHaveCount(0)
    await page.keyboard.press('ArrowRight')
    await expect(page.getByText('3 / 3')).toBeVisible()
  })
})
