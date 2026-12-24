// New session in a folder that is missing, in a real browser: it asks first, and Create makes it and starts there.
import { expect, test } from '@playwright/test'
import { openDemo } from './demo'

for (const [name, context] of [
  ['desktop', { viewport: { width: 1280, height: 800 } }],
  ['phone', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true }],
] as const)
  test(`${name}: a missing folder is created only after asking`, async ({ browser }, info) => {
    const page = await openDemo(browser, '', { ...context })
    await page.getByRole('button', { name: 'New session' }).first().click()
    const dialog = page.getByRole('dialog', { name: 'New session' })
    const folder = dialog.getByRole('combobox', { name: 'Directory' })
    await folder.fill('~/code/launch-plan')
    await dialog.getByRole('button', { name: 'Start' }).click()
    const create = dialog.getByRole('button', { name: 'Create and start' })
    // The whole buttons, without scrolling: they come at the end of a form that scrolls.
    await expect(create).toBeInViewport({ ratio: 1 })
    await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeInViewport({ ratio: 1 })
    await expect(dialog.getByText('/home/dev/code/launch-plan')).toBeVisible()
    await page.screenshot({ path: info.outputPath(`missing-folder-${name}.png`) })
    await folder.fill('~/code/launch-plans')
    await expect(create).toBeHidden()
    await folder.fill('~/code/launch-plan')
    await create.click()
    await expect(page).toHaveURL(/\/s\/new-1/)
  })

test('phone: the folders there are offered as a path is typed, one level at a time', async ({ browser }, info) => {
  const page = await openDemo(browser, '', { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })
  await page.getByRole('button', { name: 'New session' }).first().click()
  const dialog = page.getByRole('dialog', { name: 'New session' })
  const folder = dialog.getByRole('combobox', { name: 'Directory' })
  await folder.fill('~/no')
  await dialog.getByRole('option', { name: '~/notes' }).tap()
  await expect(folder).toHaveValue('~/notes')
  await expect(dialog.getByRole('listbox')).toBeHidden()
  await folder.pressSequentially('/')
  await expect(dialog.getByRole('listbox').getByRole('option')).toHaveText(['~/notes/meetings', '~/notes/reading'])
  await page.screenshot({ path: info.outputPath('folders-phone.png') })
})
