import { expect, test } from '@playwright/test'
import { openDemo } from './demo'
import { settled } from './settled'

// A file an agent links in its reply, on what the owner reads on: a foldable folded and unfolded, a computer. Real
// layout and the real Back: what the component tests (`linked-file.test.tsx`) cannot see.
const SCREENS = [
  { name: 'folded', width: 412, height: 915, touch: true },
  { name: 'unfolded', width: 832, height: 838, touch: true },
  { name: 'desktop', width: 1440, height: 900, touch: false },
]
for (const { name, width, height, touch } of SCREENS)
  test(`${name}: a linked file opens over the conversation, its path stays above it, and Back returns to the same place`, async ({
    browser,
  }) => {
    const page = await openDemo(browser, '?files#/d/demo/s/plan-launch', {
      viewport: { width, height },
      hasTouch: touch,
      isMobile: touch,
      reducedMotion: 'reduce',
    })
    const link = page.getByRole('button', { name: 'price.ts' })
    await link.scrollIntoViewIfNeeded()
    await settled(page)
    const [url, before] = [page.url(), (await link.boundingBox())!]
    await (touch ? link.tap() : link.click())
    const sheet = page.getByRole('dialog', { name: 'price.ts' })
    await expect(sheet.getByText('export function formatPrice')).toBeVisible()
    const path = sheet.getByText('/home/dev/code/web-app/src/billing/price.ts')
    await expect(path).toBeInViewport({ ratio: 1 })
    // Read to its end: the path has not moved, and nothing runs off the side.
    const [head, last] = [(await path.boundingBox())!, sheet.getByText('PLAN_40')]
    await sheet.locator('pre').evaluate((pre) => pre.scrollIntoView({ block: 'end' }))
    await expect(last).toBeVisible()
    expect(await path.boundingBox()).toEqual(head)
    expect(await sheet.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0)

    await page.goBack()
    await expect(sheet).toBeHidden()
    expect(page.url()).toBe(url)
    expect(await link.boundingBox()).toEqual(before)
    await expect(link).toBeFocused()

    // A picture is in the viewer, which takes the sheet's place: one Back closes it too.
    await page.getByRole('button', { name: 'the billing page' }).click()
    await expect(page.getByTestId('image-stage').getByRole('img', { name: 'billing-vat.png' })).toBeVisible()
    await settled(page)
    await page.goBack()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(page.url()).toBe(url)
    await page.context().close()
  })
