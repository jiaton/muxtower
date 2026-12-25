// What the agent thought, in a conversation (the demo's "Plan the launch" with a turn of 20 tool calls and a thought
// before each, `?thoughts=20`): each one line, whatever its length, on a phone and a desktop; a tap opens it in place.
import { expect, test } from '@playwright/test'
import { openDemo, routeDrawn } from './demo'

for (const [name, viewport] of [
  ['phone', { width: 390, height: 844 }],
  ['desktop', { width: 1280, height: 900 }],
] as const)
  test(`${name}: thoughts are one line each, and a tap opens one in place`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await openDemo(page, '?thoughts=20#/d/demo/s/plan-launch')
    const log = page.getByRole('log', { name: 'Conversation' })
    await routeDrawn(log)
    await expect(log.getByText('All pricing tests pass.')).toBeInViewport()
    const thoughts = log.getByRole('button', { name: /^Thought · / })
    await expect(thoughts.last()).toBeInViewport()
    if (process.env.THOUGHTS_SHOTS) await page.screenshot({ path: `${process.env.THOUGHTS_SHOTS}/${name}-end.png` })

    // The longest is cut to its line, and the page is no wider for it.
    const long = log.getByRole('button', { name: /^Thought · The fallback has to stay/ }).last()
    await long.scrollIntoViewIfNeeded()
    const height = (await thoughts.last().boundingBox())!.height
    expect((await long.boundingBox())!.height).toBe(height)
    expect(await log.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)

    // Away from the end, which the view would keep in place instead (as it does when a tool run opens there).
    await log.evaluate((el) => (el.scrollTop = el.scrollHeight - el.clientHeight - 120))
    await expect(long).toBeInViewport()
    const top = (await long.boundingBox())!.y
    await long.click()
    await expect(log.getByText('I check who imports it before I take it out.')).toBeVisible()
    expect(Math.abs((await long.boundingBox())!.y - top)).toBeLessThanOrEqual(1)
    if (process.env.THOUGHTS_SHOTS) await page.screenshot({ path: `${process.env.THOUGHTS_SHOTS}/${name}-open.png` })
    await long.click()
    await expect(log.getByText('I check who imports it before I take it out.')).toHaveCount(0)

    // One run of tool calls, not twenty.
    const run = log.getByRole('button', { name: /^Read 7 files, searched 4 times, edited 6 files, ran 3 commands/ })
    await run.scrollIntoViewIfNeeded()
    await expect(run).toBeVisible()
    if (process.env.THOUGHTS_SHOTS) await page.screenshot({ path: `${process.env.THOUGHTS_SHOTS}/${name}-run.png` })
  })
