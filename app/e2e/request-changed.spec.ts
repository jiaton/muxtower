// A request that takes another's place under the finger (`usePromptReady`) and an answer that came too late for the last one
// (`RefusalNote`): what lower tests cannot see is the real layout, the words in view and nothing jumping as the buttons
// wait. The demo's `?prompt=permission&changes` (`demo/prompt-knob.ts`).
import { expect, type Browser, type Locator } from '@playwright/test'
import { PROMPT_ARM_MS } from '../src/lib/shortcuts'
import { openDemo, test } from './demo'

declare global {
  interface Window {
    muxtowerChange: (to?: null) => void
  }
}

const CHANGED = 'The request changed. Nothing was approved. This is the new one.'
const GONE = 'Already answered. Nothing was sent.'
const SHOTS = process.env.MUXTOWER_SHOTS // a folder: pictures of both states are kept there

async function open(browser: Browser, width: number, place: string, scheme: 'light' | 'dark') {
  const context = await browser.newContext({
    viewport: { width, height: width === 412 ? 915 : 838 },
    hasTouch: true,
    isMobile: true,
    colorScheme: scheme,
  })
  // For the pictures alone, the buttons wait long enough to be drawn so.
  if (SHOTS)
    await context.addInitScript((ms) => {
      const real = window.setTimeout.bind(window)
      window.setTimeout = ((run: () => void, after?: number, ...rest: unknown[]) =>
        real(run, after === ms ? 2500 : after, ...rest)) as typeof window.setTimeout
    }, PROMPT_ARM_MS)
  return openDemo(await context.newPage(), `?prompt=permission&changes#${place}`)
}

/** Taps it in the moment the request changes, before the page has heard. */
const tapLate = (button: Locator, to?: null) =>
  button.evaluate((el: HTMLElement, gone) => {
    window.muxtowerChange(gone ? null : undefined)
    el.click()
  }, to === null)

for (const width of [412, 832] as const)
  for (const scheme of ['light', 'dark'] as const)
    test.describe(`at ${width} px, ${scheme}`, () => {
      const shot = (at: Locator, name: string) =>
        SHOTS ? at.screenshot({ path: `${SHOTS}/${name}-${width}-${scheme}.png`, animations: 'disabled' }) : undefined

      test('in the opened session', async ({ browser }) => {
        const page = await open(browser, width, '/d/demo/s/shop-api', scheme)
        const sheet = page.getByRole('region', { name: 'Needs you' })
        const yes = sheet.getByRole('button', { name: 'Yes', exact: false }).first()
        await expect(yes).toBeVisible()
        await tapLate(yes)
        await expect(sheet.getByText(CHANGED)).toBeInViewport({ ratio: 1 })
        await expect(sheet.getByText('db:migrate')).toBeVisible()
        if (SHOTS) await expect(yes).toBeDisabled()
        await shot(page.locator('body'), 'session-not-ready')
        await expect(yes).toBeEnabled()
        await shot(page.locator('body'), 'session-refused')
        await tapLate(yes, null)
        await expect(sheet).toBeHidden()
        await expect(page.getByText(GONE).last()).toBeInViewport({ ratio: 1 }) // after the list's, where that shows beside it
        await shot(page.locator('body'), 'session-gone')
      })

      const inList = async (browser: Browser) => {
        const page = await open(browser, width, '/', scheme)
        const row = page.locator('[data-row$="/shop-api"]').first()
        const yes = row.getByRole('button', { name: 'Yes', exact: false }).first()
        await yes.scrollIntoViewIfNeeded()
        return { page, row, yes }
      }

      test('in the list, its row as tall as ever', async ({ browser }) => {
        const { page, row, yes } = await inList(browser)
        const before = (await row.boundingBox())!
        await page.evaluate(() => window.muxtowerChange())
        await expect(yes).toBeDisabled()
        expect((await row.boundingBox())!).toEqual(before)
        await shot(row, 'row-not-ready')
        await expect(yes).toBeEnabled()
      })

      test('in the list, an answer too late', async ({ browser }) => {
        const { row, yes } = await inList(browser)
        await tapLate(yes)
        await expect(row.getByText(CHANGED)).toBeInViewport({ ratio: 1 })
        await expect(yes).toBeEnabled()
        await shot(row, 'row-refused')
        await tapLate(yes, null)
        await expect(row.getByText(GONE)).toBeInViewport({ ratio: 1 })
        await shot(row, 'row-gone')
      })
    })
