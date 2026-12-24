// Read aloud on a hub with no voice, as the demo's: the ways to ask for it say why nothing is said and lead to
// the setting, and the browser's own voice is never used. What lower tests cannot see: the notice in the real
// page (in view, over the footer, on a phone too) and Settings opened on that setting.
import { expect, test, type Browser, type Page } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

const WHY = 'Read aloud needs a voice, and none is set up on the hub.'

type Clip = { muxtowerClip: { live: (state: object) => void }; saidByBrowser: number }

async function open(browser: Browser, session: string, width: number, touch: boolean, readAloud = false) {
  const context = await browser.newContext({ viewport: { width, height: 760 }, hasTouch: touch, isMobile: touch })
  await context.addInitScript((on) => {
    Object.assign(window, { saidByBrowser: 0 })
    speechSynthesis.speak = () => void ((window as unknown as { saidByBrowser: number }).saidByBrowser += 1)
    if (on) localStorage.setItem('muxtower.read-aloud', JSON.stringify({ state: { readAloud: true }, version: 1 }))
  }, readAloud)
  return openDemo(await context.newPage(), `?clip#/d/demo/s/${session}`)
}

/** The notice whole in view; its button opens Settings on the voice's setting. */
async function leadsToTheSetting(page: Page) {
  await expect(page.getByText(WHY)).toBeInViewport({ ratio: 1 })
  const button = page.getByRole('button', { name: 'Open settings' })
  await expect(button).toBeInViewport({ ratio: 1 })
  expect(await page.evaluate(() => (window as unknown as Clip).saidByBrowser)).toBe(0)
  await button.click()
  await expect(page).toHaveURL(/settings\/voice/)
  const setting = page.getByText('Voice made by')
  await routeDrawn(setting)
  await expect(setting).toBeInViewport()
}

for (const [width, touch] of [
  [368, true],
  [1280, false],
] as const) {
  test.describe(`at ${width} px${touch ? ', touch' : ''}`, () => {
    test('Play says why nothing is read aloud, and leads to the setting', async ({ browser }) => {
      const page = await open(browser, 'release-notes', width, touch)
      if (touch) {
        await page.getByRole('button', { name: 'More actions' }).click()
        await page.getByRole('menuitem', { name: 'Read the last reply aloud' }).click()
      } else await page.getByRole('button', { name: 'Read the last reply aloud' }).click()
      await leadsToTheSetting(page)
    })

    test('in Live, Read aloud turned on before is no toggle but the same way to the setting', async ({ browser }) => {
      const page = await open(browser, 'docs', width, touch, true)
      await page.evaluate(() => (window as unknown as Clip).muxtowerClip.live({ phase: 'listening', commands: { state: 'ready' } }))
      await page.getByRole('button', { name: 'Read aloud needs a voice: how to set one up' }).click()
      await expect(page.getByRole('group', { name: 'Read aloud' })).toBeHidden()
      await leadsToTheSetting(page)
    })
  })
}
