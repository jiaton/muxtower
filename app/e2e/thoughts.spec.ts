// What the agent thought, in a conversation (the demo's "Plan the launch" with a turn of 20 tool calls and a thought
// before each, `?thoughts=20`), on a phone and a desktop: the thoughts between the calls fold into the run's one line and
// stand among the calls once it is open; the one before the first call keeps a line of its own.
import { expect, test, type Locator } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

/** Opens a thought, whose text comes a while after the tap (`?latency`), and how far its line moved at most until the
 *  text was there, looked at in every frame. */
async function openLate(line: Locator, text: Locator) {
  const seen = await line.evaluateHandle((el) => {
    const top = el.getBoundingClientRect().top
    const seen = { moved: 0, waited: false }
    requestAnimationFrame(function look() {
      seen.moved = Math.max(seen.moved, Math.abs(el.getBoundingClientRect().top - top))
      seen.waited ||= !!document.querySelector('[aria-label="Loading the thought"]')
      requestAnimationFrame(look)
    })
    return seen
  })
  await line.click()
  await expect(text).toBeVisible()
  await line.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))) // drawn with it
  return seen.jsonValue()
}

for (const [name, viewport] of [
  ['phone', { width: 390, height: 844 }],
  ['desktop', { width: 1280, height: 900 }],
] as const)
  test(`${name}: thoughts fold into the run they stand in, and open in place among its calls`, async ({ page }) => {
    const shot = async (what: string) => {
      if (process.env.THOUGHTS_SHOTS) await page.screenshot({ path: `${process.env.THOUGHTS_SHOTS}/${name}-${what}.png` })
    }
    await page.setViewportSize(viewport)
    await openDemo(page, '?thoughts=20&latency=700#/d/demo/s/plan-launch')
    const log = page.getByRole('log', { name: 'Conversation' })
    await routeDrawn(log)
    await expect(log.getByText('All pricing tests pass.')).toBeInViewport()

    // Folded: one line for the run, and the thought before it on its own, all in view with the reply.
    const run = log.getByRole('button', { name: 'Read 7 files, searched 4 times, edited 6 files, ran 3 commands · 19 thoughts' })
    const thoughts = log.getByRole('button', { name: /^Thought · / })
    await expect(run).toBeInViewport()
    await expect(thoughts).toHaveCount(1)
    await expect(thoughts).toHaveAccessibleName('Thought · The checklist says prices come from the API now')
    await expect(thoughts).toBeInViewport()
    await shot('folded')

    // Tapped at the conversation's very end, the run opens where it stands: its line does not scroll away.
    const atEnd = () => log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop)
    expect(await atEnd()).toBeLessThanOrEqual(1)
    const y = async (what: Locator) => (await what.boundingBox())!.y
    const line = await y(run)
    // Open: the calls and the thoughts in the order they came, each thought cut to one line.
    await run.click()
    const steps = log.getByRole('listitem').filter({ has: page.locator('pre, button') })
    await expect(steps).toHaveCount(39)
    expect(Math.abs((await y(run)) - line)).toBeLessThanOrEqual(1)
    expect(await atEnd()).toBeGreaterThan(100) // the end is below now, not kept in view
    expect((await steps.allTextContents()).slice(0, 5)).toEqual([
      expect.stringContaining('src/pricing/page.tsx'),
      expect.stringContaining('Two places still name the old table'),
      expect.stringContaining('PRICE_TABLE'),
      expect.stringContaining('The fallback has to stay'),
      expect.stringContaining('src/pricing/region.ts'),
    ])
    const long = steps.getByRole('button', { name: /^Thought · The fallback has to stay/ }).first()
    const short = steps.getByRole('button', { name: /^Thought · Two places/ }).first()
    expect((await long.boundingBox())!.height).toBe((await short.boundingBox())!.height)
    expect(await log.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)

    // So does a thought in it.
    await run.evaluate((el) => el.scrollIntoView({ block: 'start' }))
    await expect(long).toBeInViewport()
    await shot('open')
    const inRun = await openLate(long, log.getByText('I check who imports it before I take it out.'))
    expect(inRun.waited).toBe(true)
    expect(inRun.moved).toBeLessThanOrEqual(1)
    await shot('thought')
    await long.click()
    await expect(log.getByText('I check who imports it before I take it out.')).toHaveCount(0)

    // Closed, and at the end again: the thought with a line of its own opens in place too.
    await run.click()
    await expect(steps).toHaveCount(0)
    await log.evaluate((el) => (el.scrollTop = el.scrollHeight))
    await expect(log.getByText('All pricing tests pass.')).toBeInViewport()
    const alone = await openLate(thoughts, log.getByText('So the page must not keep its own table.'))
    expect(alone.waited).toBe(true)
    expect(alone.moved).toBeLessThanOrEqual(1)
  })
