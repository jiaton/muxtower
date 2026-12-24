import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

/** The paths posted to, from the page's start. The demo answers inside the page, by a `fetch` of its own, so the
 *  browser's requests show none: whatever `fetch` the page sets is wrapped, before its client takes it. */
async function recordPosts(page: Page) {
  await page.addInitScript(() => {
    const posts: string[] = []
    const recording =
      (real: typeof fetch): typeof fetch =>
      (input, init) => {
        const request = new Request(input, init)
        if (request.method === 'POST') posts.push(new URL(request.url).pathname)
        return real(request)
      }
    let current = recording(globalThis.fetch.bind(globalThis))
    Object.defineProperty(globalThis, 'fetch', { configurable: true, get: () => current, set: (real) => (current = recording(real)) })
    Object.assign(globalThis, { posts })
  })
  return () => page.evaluate(() => (globalThis as unknown as { posts: string[] }).posts)
}

for (const width of [320, 1440]) {
  test('side chat keeps the main draft separate at ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 840 })
    const posted = await recordPosts(page)
    await openDemo(page, '#/d/demo/s/docs')
    const open = page.getByRole('button', { name: 'Open side chat' })
    await expect(open).toBeVisible()
    const main = page.locator('textarea:visible').first()
    await main.fill('Main draft')
    await open.click()
    const dialog = page.getByRole('dialog', { name: 'Side chat' })
    const box = dialog.getByLabel('Side chat question')
    await box.fill('Which section?')
    await dialog.getByRole('button', { name: 'Send side chat message' }).click()
    await expect(dialog.getByText(/Demo side-chat reply/)).toBeVisible()
    expect(await dialog.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
    // The answer goes into the session's box after the draft, and nothing is sent.
    await dialog.getByRole('button', { name: 'Send to session' }).click()
    const both = /^Main draft\n\nFrom side chat:\nDemo side-chat reply/
    await expect(main).toHaveValue(both)
    if (width === 320) {
      await expect(dialog).toHaveCount(0) // as wide as the screen: closed, the box shows
      await expect(main).toBeInViewport()
      await page.getByRole('button', { name: /^Open side chat/ }).click()
    } else await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: 'New side chat' }).click()
    await expect(dialog.getByText('Ask on the side')).toBeVisible()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(main).toHaveValue(both)
    // Typed into the session only by its own Send.
    const typed = async () => (await posted()).filter((path) => path === '/v1/sessions/docs/input').length
    expect(await typed()).toBe(0)
    await page.getByRole('button', { name: 'Send', exact: true }).click()
    await expect.poll(typed).toBe(1)
  })
}
