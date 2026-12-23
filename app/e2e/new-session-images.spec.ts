// The New session dialog's first message with pictures, in a real browser: pasted and picked (drawn here, none
// kept in the repo), one removed; the session started says its first message waits for its agent, and has it once
// sent. The demo's agent never gets ready here (`?ready=never`), so nothing hangs on how fast its page loads.
import { expect, test } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

for (const [name, context] of [
  ['desktop', { viewport: { width: 1280, height: 800 } }],
  ['phone', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }],
] as const)
  test(`${name}: a session started with a picture in its first message`, async ({ browser }) => {
    const page = await openDemo(browser, '?ready=never', { ...context })
    await page.getByRole('button', { name: 'New session' }).first().click()
    const dialog = page.getByRole('dialog', { name: 'New session' })
    const box = dialog.getByRole('textbox', { name: /First message/ })
    await box.fill('Match the colour of this picture')
    const drawn = await box.evaluate(async (el) => {
      const canvas = Object.assign(document.createElement('canvas'), { width: 48, height: 48 })
      const ctx = canvas.getContext('2d')!
      ctx.fillStyle = 'teal'
      ctx.fillRect(0, 0, 48, 48)
      const blob = await new Promise<Blob>((resolve) => canvas.toBlob((b) => resolve(b!)))
      const data = new DataTransfer()
      data.items.add(new File([blob], 'made-up.png', { type: 'image/png' }))
      el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
      return canvas.toDataURL().split(',')[1]!
    })
    await expect(dialog.getByRole('img', { name: 'Picture 1' })).toBeVisible()
    await dialog
      .locator('input[data-picker="photos"]')
      .setInputFiles({ name: 'second.png', mimeType: 'image/png', buffer: Buffer.from(drawn, 'base64') })
    await expect(dialog.getByRole('img', { name: 'Picture 2' })).toBeVisible()
    await dialog.getByRole('button', { name: 'Remove picture 2' }).click()
    await expect(dialog.getByRole('img', { name: /^Picture/ })).toHaveCount(1)
    await expect(box).toHaveValue('Match the colour of this picture')

    await dialog.getByRole('button', { name: 'Start' }).click()
    await expect(page).toHaveURL(/\/s\/new-1/)
    await routeDrawn(page.getByText('First message waits until the agent is ready'))
    await expect(page.getByRole('button', { name: 'Cancel and delete its text and pictures' })).toBeVisible()
    // The card's own Send, beside that Cancel: the message box has one too.
    const card = page.locator('div', { has: page.getByText('First message waits until the agent is ready') }).last()
    await card.getByRole('button', { name: 'Send', exact: true }).click()
    await expect(page.getByText('First message waits until the agent is ready')).toHaveCount(0)
    await page.getByRole('radio', { name: 'Conversation' }).click()
    await expect(page.getByRole('log', { name: 'Conversation' }).getByText('Match the colour of this picture')).toBeVisible()
  })
