import { expect, type Page } from '@playwright/test'
import { openDemo, test } from './demo'

const SIZES = { phone: { width: 412, height: 900 }, unfolded: { width: 832, height: 900 }, desktop: { width: 1440, height: 900 } }

/** Nothing of the page reaches past its edge. */
const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)

for (const [name, viewport] of Object.entries(SIZES))
  test(`triggers on ${name}: a new timer is made by keyboard, stands in the list, and is changed`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await openDemo(page, '#/triggers')
    await expect(page.getByRole('button', { name: /^check-ci/ })).toBeVisible()
    expect(await overflow(page)).toBe(0)
    await page.getByRole('button', { name: 'New', exact: true }).press('Enter')
    const form = page.getByRole('dialog', { name: 'New trigger' })
    await form.getByRole('radio', { name: 'Repeats' }).press('Enter')
    await form.getByLabel('Every', { exact: true }).fill('30')
    await form.getByLabel('Session').selectOption({ label: 'infra · infra' })
    await form.getByRole('textbox', { name: 'What' }).fill('Look at the disk. Say so when it is nearly full.')
    await expect(form.getByText(/^48 runs a day/)).toBeVisible()
    await form.getByRole('button', { name: 'Create' }).press('Enter')
    await expect(form).toBeHidden()
    const row = page.getByRole('listitem').filter({ hasText: 'look-at-the' })
    await expect(row).toContainText('every 30 min')
    await row.getByRole('button', { name: /^More/ }).press('Enter')
    await page.getByRole('menuitem', { name: /Edit/ }).click()
    const edit = page.getByRole('dialog', { name: 'Edit look-at-the' })
    await edit.getByLabel('Unit').selectOption('days')
    await edit.getByLabel('Time', { exact: true }).fill('09:00')
    await edit.getByRole('button', { name: 'Sat' }).press('Space')
    await edit.getByRole('button', { name: 'Sun' }).press('Space')
    await edit.getByRole('button', { name: 'Save' }).click()
    await expect(row).toContainText('every day 09:00')
    expect(await overflow(page)).toBe(0)
  })

test('folded and unfolded: an opened trigger stays open, and a half filled form loses nothing', async ({ page }) => {
  await page.setViewportSize(SIZES.phone)
  await openDemo(page, '#/triggers')
  await page.getByRole('button', { name: /^check-ci/ }).click()
  const opened = page.getByRole('dialog', { name: 'check-ci' })
  await expect(opened.getByText('nothing new ×5')).toBeVisible()
  await page.setViewportSize(SIZES.unfolded)
  await expect(page.locator('[data-component="triggers"]')).toBeVisible()
  await expect(opened.getByText('nothing new ×5')).toBeVisible()
  await page.setViewportSize(SIZES.phone)
  await expect(page.locator('[data-component="triggers"]')).toBeHidden()
  await expect(opened.getByText('nothing new ×5')).toBeVisible()
  await page.setViewportSize(SIZES.unfolded)
  await expect(page.locator('[data-component="triggers"]')).toBeVisible()
  await opened.getByRole('button', { name: 'Close' }).click()

  await page.getByRole('button', { name: 'New', exact: true }).click()
  const form = page.getByRole('dialog', { name: 'New trigger' })
  await form.getByRole('radio', { name: 'Repeats' }).click()
  await form.getByLabel('Every', { exact: true }).fill('45')
  await form.getByRole('textbox', { name: 'What' }).fill('Look at the')
  await form.getByRole('button', { name: /^More/ }).click()
  await form.getByLabel('Ends').selectOption('count')
  await form.getByRole('textbox', { name: 'Runs' }).fill('7')
  const typed = async () => {
    await expect(form.getByLabel('Every', { exact: true })).toHaveValue('45')
    await expect(form.getByRole('textbox', { name: 'What' })).toHaveValue('Look at the')
    await expect(form.getByRole('textbox', { name: 'Runs' })).toHaveValue('7')
  }
  await page.setViewportSize(SIZES.phone)
  await expect(page.locator('[data-component="triggers"]')).toBeHidden()
  await typed()
  await page.setViewportSize(SIZES.unfolded)
  await expect(page.locator('[data-component="triggers"]')).toBeVisible()
  await typed()
})

test('a new one on a short phone: the line about asking an agent leaves Create on the screen', async ({ browser }) => {
  const viewport = { width: 412, height: 740 }
  const page = await openDemo(browser, '#/triggers', { viewport, screen: viewport, hasTouch: true, isMobile: true })
  await page.getByRole('button', { name: 'New', exact: true }).click()
  const form = page.getByRole('dialog', { name: 'New trigger' })
  await expect(form.getByText(/^Ask an agent in its session: /)).toBeVisible()
  for (const kind of ['Once', 'Repeats', 'From outside']) {
    await form.getByRole('radio', { name: kind }).click()
    await expect(form.getByRole('button', { name: 'Create' })).toBeInViewport({ ratio: 1 })
  }
})
