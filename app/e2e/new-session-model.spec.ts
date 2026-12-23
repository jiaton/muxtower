// The New session dialog's model and effort, in a real browser: the agent's default first, a pick named beside
// "Advanced" once that is closed, and none to pick where the extra arguments set it already.
import { expect, test } from '@playwright/test'
import { openDemo } from './demo'

for (const [name, context] of [
  ['desktop', { viewport: { width: 1280, height: 800 } }],
  ['phone', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }],
] as const)
  test(`${name}: a session started with a model and an effort`, async ({ browser }) => {
    const page = await openDemo(browser, '', { ...context })
    await page.getByRole('button', { name: 'New session' }).first().click()
    const dialog = page.getByRole('dialog', { name: 'New session' })
    const advanced = dialog.locator('summary')
    await expect(advanced).toHaveText('Advanced')
    await advanced.click()
    const model = dialog.getByRole('combobox', { name: 'Model' })
    const effort = dialog.getByRole('combobox', { name: 'Effort' })
    await expect(model).toHaveValue('')
    await model.selectOption('Opus')
    await effort.selectOption('High')
    await advanced.click()
    await expect(model).toBeHidden()
    await expect(advanced).toHaveText('Advanced · Opus · High')

    await advanced.click()
    const extra = dialog.getByRole('textbox', { name: /Extra arguments/ })
    await extra.fill('--model haiku')
    await expect(model).toBeDisabled()
    await expect(advanced).toHaveText('Advanced · High')
    await extra.fill('')
    await expect(model).toHaveValue('opus')
    await dialog.getByRole('button', { name: 'Start' }).click()
    await expect(page).toHaveURL(/\/s\/new-1/)
  })
