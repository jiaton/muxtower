import { expect, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'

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
  for (const kind of ['Once', 'Repeats', 'A session…', 'From outside']) {
    await form.getByRole('radio', { name: kind }).click()
    await expect(form.getByRole('button', { name: 'Create' })).toBeInViewport({ ratio: 1 })
  }
})

/** What `el` scrolls in, scrolled to its start. */
const toStart = (el: Element) => {
  let at = el.parentElement!
  while (!/auto|scroll/.test(getComputedStyle(at).overflowY)) at = at.parentElement!
  at.scrollTop = 0
}

test('the longest form on a phone: Create and what is said above it stay in reach, and go along with it over a keyboard', async ({
  browser,
}) => {
  const viewport = { width: 412, height: 740 }
  const page = await openDemo(browser, '?events=round#/triggers', { viewport, screen: viewport, hasTouch: true, isMobile: true })
  await page.getByRole('button', { name: 'New', exact: true }).click()
  const form = page.getByRole('dialog', { name: 'New trigger' })
  await form.getByRole('radio', { name: 'A session…' }).click()
  await form.getByLabel('Watched session', { exact: true }).selectOption('laptop~shop-api-ui')
  for (const [n, id] of [[2, 'web-app'], [3, 'laptop~infra']] as const) {
    await form.getByRole('button', { name: 'Another session' }).click()
    await form.getByLabel(`Watched session ${n}`, { exact: true }).selectOption(id)
  } // prettier-ignore
  await form.getByLabel('Session', { exact: true }).selectOption('docs-site')
  const [circle, create, more] = [
    form.getByText(/^Goes round with review-it/),
    form.getByRole('button', { name: 'Create' }),
    form.getByRole('button', { name: /^More/ }),
  ]
  const foot = page.locator('[data-dialog-foot]')
  await create.evaluate(toStart)
  for (const at of [circle, create]) await expect(at).toBeInViewport({ ratio: 1 })
  await expect(foot).toHaveAttribute('data-more', '')
  // What passes under it does not show below it.
  const under = await create.evaluate((el) => {
    const at = el.getBoundingClientRect()
    return !!document.elementFromPoint(at.x + at.width / 2, at.bottom + 12)?.closest('[data-dialog-foot]')
  })
  expect(under).toBe(true)
  // At its end nothing is under it, and no rule says so.
  await create.evaluate(toEnd)
  await expect(foot).not.toHaveAttribute('data-more', '')
  const [last, first] = [(await more.boundingBox())!, (await circle.boundingBox())!]
  expect(last.y + last.height).toBeLessThanOrEqual(first.y)
  // A keyboard leaves about this much: the form has it for itself.
  await page.setViewportSize({ width: 412, height: 540 })
  await create.evaluate(toStart)
  await expect(create).not.toBeInViewport()
  await create.evaluate(toEnd)
  await expect(create).toBeInViewport({ ratio: 1 })
})

/** What `el` scrolls in, scrolled as far as it goes: `scrollIntoView` stops short of the room kept at its end. */
const toEnd = (el: Element) => {
  let at = el.parentElement!
  while (!/auto|scroll/.test(getComputedStyle(at).overflowY)) at = at.parentElement!
  at.scrollTop = at.scrollHeight
}

// A phone upright, one on its side, and one with its keyboard open.
test('on a phone two examples and more stand in the form’s row, and the picked one is seen whole, clear of the fading edges', async ({
  page,
}) => {
  await page.setViewportSize(SIZES.phone)
  await openDemo(page, '#/triggers')
  await page.getByRole('button', { name: 'New', exact: true }).click()
  const row = page.getByRole('dialog', { name: 'New trigger' }).getByRole('group', { name: 'Examples' })
  const whole = () =>
    row.evaluate((group) => {
      const box = group.querySelector('[data-scroll-row]')!
      const [left, right] = [box.getBoundingClientRect().left, box.getBoundingClientRect().right]
      const fade = (side: string) => parseFloat(getComputedStyle(box).getPropertyValue(`--fade-${side}`)) * 16
      const inside = (b: Element, by = 0) =>
        b.getBoundingClientRect().left >= left + by * fade('start') - 1 && b.getBoundingClientRect().right <= right - by * fade('end') + 1
      const chips = [...group.querySelectorAll('[aria-pressed]')]
      const picked = chips.find((c) => c.getAttribute('aria-pressed') === 'true')
      return { chips: chips.filter((c) => inside(c)).length, picked: !!picked && inside(picked, 1) }
    })
  expect((await whole()).chips).toBeGreaterThanOrEqual(2)
  for (const chip of await row.locator('[aria-pressed]').all()) {
    await chip.click()
    await expect.poll(async () => (await whole()).picked).toBe(true)
  }
})

test('on a phone a name in the list is whole beside what its trigger waits for', async ({ page }) => {
  await page.setViewportSize(SIZES.phone)
  await openDemo(page, '#/triggers')
  const row = page.locator('[data-trigger="weekly-notes"]')
  await expect(row).toContainText('once quiet')
  const name = row.getByText('weekly-notes', { exact: true })
  expect(await name.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
  await name.click()
  await expect(page.getByRole('dialog', { name: 'weekly-notes' }).getByText(/once API reference pages is quiet/)).toBeVisible()
})

for (const [where, viewport, path] of [
  ['opened on a phone', { width: 412, height: 915 }, '#/triggers'],
  ['opened in a low window', { width: 915, height: 412 }, '#/triggers'],
  ['in its session, in a low window', { width: 412, height: 520 }, '#/d/demo/s/laptop~shop-api-ui'],
] as const)
  test(`the fullest approval card ${where}: all of it can be read, and the answers stay in reach`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await openDemo(page, `?asks=full${path}`)
    if (path === '#/triggers') await page.getByRole('button', { name: /^evening-review/ }).click()
    const card = page.getByRole('listitem', { name: 'Trigger evening-review' })
    const answers = [card.getByRole('button', { name: 'Reject' }), card.getByRole('button', { name: 'Approve' })]
    await routeDrawn(answers[1]!)
    const last = card.getByText('checkout page (worker@acme/shop-api)')
    for (const at of [card.getByText('Approve trigger evening-review?'), card.getByText('Bypass permissions, above your default'), last]) {
      await at.evaluate((el) => el.scrollIntoView({ block: 'center' }))
      await expect(at).toBeInViewport({ ratio: 1 })
      for (const answer of answers) await expect(answer).toBeInViewport({ ratio: 1 })
    }
    // Scrolled up again, its text passes under the answers and does not show below them.
    await card.getByText('Approve trigger evening-review?').evaluate((el) => el.scrollIntoView({ block: 'center' }))
    const under = await answers[1]!.evaluate((el) => {
      const at = el.getBoundingClientRect()
      return [16, 20].map(
        (y) => !!document.elementFromPoint(at.x + at.width / 2, at.bottom + y)?.closest('[data-component="trigger-answers"]'),
      )
    })
    expect(under).toEqual([true, true])
    // Scrolled to its end, the answers stand under the last line, not over it.
    await card.evaluate(toEnd)
    const [line, answer] = [(await last.boundingBox())!, (await answers[1]!.boundingBox())!]
    expect(line.y + line.height).toBeLessThanOrEqual(answer.y)
    // Refused, pressed from the top of the card (changed on another device as the owner says yes): why, and both answers, in view.
    const top = card.getByText('Approve trigger evening-review?')
    await top.evaluate((el) => el.scrollIntoView({ block: 'center' }))
    await answers[1]!.click()
    await page
      .getByRole('alertdialog')
      .getByRole('button', { name: 'Approve' })
      .evaluate(async (yes: HTMLElement) => {
        const headers = { Authorization: 'Bearer demo', 'Content-Type': 'application/json' }
        const url = 'https://daemon.demo.invalid/v1/triggers'
        const list = (await (await fetch(url, { headers })).json()) as { id: string; name: string; instruction: string }[]
        const { id, instruction } = list.find((t) => t.name === 'evening-review')!
        const body = JSON.stringify({ instruction: `${instruction} Say how long it took.` })
        const changed = fetch(`${url}/${id}`, { method: 'PATCH', headers, body })
        yes.click()
        await changed
      })
    const why = card.getByRole('alert')
    await expect(why).toHaveText(/evening-review changed since you saw it/)
    await expect(page.getByRole('alertdialog')).toBeHidden()
    for (const seen of [top, why, ...answers]) await expect(seen).toBeInViewport({ ratio: 1 })
    // The card still scrolls, to its end and above its foot.
    await card.evaluate(toEnd)
    await expect(top).not.toBeInViewport()
    for (const seen of [last, why, ...answers]) await expect(seen).toBeInViewport({ ratio: 1 })
    const [end, foot] = [(await last.boundingBox())!, (await why.boundingBox())!]
    expect(end.y + end.height).toBeLessThanOrEqual(foot.y)
    // Nothing is cut at the side: a long address breaks.
    expect(await card.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
    expect(await overflow(page)).toBe(0)
  })
