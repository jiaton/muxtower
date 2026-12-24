import { expect, test } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

// A picture sent from the message box waits at the conversation's end as words do: drawn there while the agent has
// not taken it in, gone once its prompt is in the conversation, and never said "Not delivered" then.
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='

for (const [name, query] of [
  ['queued', '?queued=laptop~infra'],
  ['taken in', ''],
] as const)
  test(`a picture sent alone, ${name}`, async ({ page }) => {
    await page.clock.install()
    await page.setViewportSize({ width: 1280, height: 840 })
    await openDemo(page, `${query}#/d/demo/s/laptop~infra`)
    await page.getByRole('radio', { name: 'Conversation' }).click()
    const log = page.getByRole('log', { name: 'Conversation' })
    await routeDrawn(log)
    const composer = page.locator('[data-component="composer"]')
    await composer
      .locator('input[data-picker="photos"]')
      .setInputFiles({ name: 'made-up.png', mimeType: 'image/png', buffer: Buffer.from(PNG, 'base64') })
    await page.clock.runFor(500) // a frame is painted before the picture is read
    await expect(composer.getByRole('img', { name: 'Picture 1' })).toBeVisible()
    await composer.getByRole('button', { name: 'Send', exact: true }).click()
    await expect(composer.getByRole('img', { name: 'Picture 1' })).toHaveCount(0)
    if (query) {
      await expect(log.getByRole('img', { name: 'Picture 1' })).toBeVisible()
      return
    }
    await page.clock.runFor(15_000)
    await expect(log.getByText('[Image #1]')).toBeVisible()
    await expect(log.locator('[data-outgoing]')).toHaveCount(0)
  })
