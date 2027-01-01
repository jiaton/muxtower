import { expect, type Browser, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'

// The owner's phone is on US Eastern, the hub on Pacific, three hours behind. It is Monday 4 January 2027, 23:30 in Los
// Angeles, and already Tuesday 02:30 in New York: the two disagree on what today is.
const NOW = '2027-01-05T07:30:00Z'
const viewport = { width: 412, height: 915 }

async function open(browser: Browser, zone: string): Promise<Page> {
  const context = await browser.newContext({ viewport, screen: viewport, hasTouch: true, isMobile: true, timezoneId: 'America/New_York' })
  const page = await context.newPage()
  await page.clock.install({ time: new Date(NOW) })
  await openDemo(page, `?zone=${zone}#/triggers`)
  return page
}
const row = (page: Page, name: string) => page.getByRole('list', { name: 'Triggers' }).getByRole('listitem').filter({ hasText: name })
const time = (form: ReturnType<Page['getByRole']>) => form.getByLabel('Time', { exact: true })

/** New's form, with where and what filled in: a session that has no timer yet, so its clock is this one's. */
async function newTimer(page: Page, what: string) {
  await page.getByRole('button', { name: 'New', exact: true }).click()
  const form = page.getByRole('dialog', { name: 'New trigger' })
  await expect(form.getByRole('option', { name: /^shop-api/ })).toBeAttached()
  await form.getByRole('combobox', { name: 'Session' }).selectOption('shop-api')
  await form.getByRole('textbox', { name: 'What' }).fill(what)
  return form
}

test('once: day and time are by the hub’s clock, and it goes off at that moment', async ({ browser }) => {
  const page = await open(browser, 'America/Los_Angeles')
  const form = await newTimer(page, 'Water the plants')
  await expect(form.getByText('Los Angeles time')).toBeVisible()
  // Today is Monday, where its clock is: 23:00 is past there.
  await form.getByRole('combobox', { name: 'Day' }).selectOption('today')
  await time(form).fill('23:00')
  await form.getByRole('button', { name: 'Create' }).click()
  await expect(form.getByText('This time is past.')).toBeVisible()
  await form.getByRole('combobox', { name: 'Day' }).selectOption('tomorrow')
  await time(form).fill('05:00')
  await expect(form.getByText('This time is past.')).toBeHidden()
  await form.getByRole('button', { name: 'Create' }).click()
  await expect(form).toBeHidden()

  // 05:00 there is 08:00 here: the list, the trigger opened, and the session's clock say this device's time, the schedule both.
  await expect(row(page, 'water-the-plants')).toContainText('once, Tue 05:00 Los Angeles (08:00 here)')
  await row(page, 'water-the-plants').getByText('water-the-plants').click()
  const opened = page.getByRole('dialog', { name: 'water-the-plants' })
  await expect(opened).toContainText('Next: 08:00')
  await opened.getByRole('button', { name: 'Edit' }).click()
  const edit = page.getByRole('dialog', { name: 'Edit water-the-plants' })
  await expect(time(edit)).toHaveValue('05:00')
  await expect(edit.getByRole('combobox', { name: 'Day' })).toHaveValue('tomorrow')
  await expect(edit.getByText('Los Angeles time (08:00 here)')).toBeVisible()
  await page.evaluate(() => (location.hash = '#/d/demo/s/shop-api'))
  const clock = page.getByRole('button', { name: 'Next run 08:00: water-the-plants' })
  await routeDrawn(clock)
  await expect(clock).toHaveText('08:00')

  // 13:00 UTC is 05:00 in Los Angeles.
  await page.clock.fastForward('05:28:00')
  await expect(page.getByRole('button', { name: /^Next run in [12] min: water-the-plants/ })).toBeVisible()
  await page.clock.fastForward('03:00')
  await expect(page.getByRole('button', { name: /water-the-plants/ })).toHaveCount(0)
  await page.evaluate(() => (location.hash = '#/triggers'))
  await page.getByRole('button', { name: /^Ended/ }).click()
  const ended = page.getByRole('list', { name: 'Ended' }).getByRole('listitem').filter({ hasText: 'water-the-plants' })
  await expect(ended).toContainText('finished 08:00')
})

test('a date typed key by key: the form stays through a year half typed, and says the time here at its end', async ({ browser }) => {
  const page = await open(browser, 'America/Los_Angeles')
  const form = await newTimer(page, 'Water the plants')
  await time(form).fill('23:45')
  await form.getByRole('combobox', { name: 'Day' }).selectOption('other')
  const date = form.getByLabel('Date', { exact: true })
  await date.focus()
  await page.keyboard.type('0108')
  for (const [key, typed] of [
    ['2', '0002-01-08'],
    ['0', '0020-01-08'],
    ['2', '0202-01-08'],
    ['7', '2027-01-08'],
  ] as const) {
    await page.keyboard.press(key)
    await expect(date).toHaveValue(typed)
  }
  await expect(form.getByText('Los Angeles time (Sat 02:45 here)')).toBeVisible()
  await expect(form.getByRole('textbox', { name: 'What' })).toHaveValue('Water the plants')
})

test('on days: the schedule says the hub’s time and the time here; the next time and the history are this device’s', async ({
  browser,
}) => {
  const page = await open(browser, 'America/Los_Angeles')
  const form = await newTimer(page, 'Read the news')
  await form.getByRole('radio', { name: 'Repeats' }).click()
  await expect(form.getByText('Los Angeles time')).toBeHidden() // every 10 minutes is the same everywhere
  await form.getByRole('combobox', { name: 'Unit' }).selectOption('days')
  await expect(form.getByText('Los Angeles time')).toBeVisible()
  await time(form).fill('23:45')
  await expect(form.getByText('Los Angeles time (Tue-Sat 02:45 here)')).toBeVisible()
  await form.getByRole('button', { name: 'Create' }).click()
  await expect(form).toBeHidden()
  // Monday 23:45 there is Tuesday 02:45 here, a quarter of an hour away.
  await expect(row(page, 'read-the-news')).toContainText('in 15 min')
  await expect(row(page, 'read-the-news')).toContainText('weekdays 23:45 Los Angeles (Tue-Sat 02:45 here)')
  // The longer words cut nothing: neither the session's name, nor the next time, nor themselves.
  const cut = () =>
    page
      .locator('[data-trigger="read-the-news"]')
      .evaluateAll((lines) =>
        lines.flatMap((line) =>
          [...line.querySelectorAll('span')]
            .filter((el) => el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
            .map((el) => el.textContent),
        ),
      )
  expect(await cut()).toEqual([])

  await expect(row(page, 'nightly-backup-check')).toContainText('every day 02:00 Los Angeles (05:00 here)')
  await row(page, 'nightly-backup-check').getByText('nightly-backup-check').click()
  const opened = page.getByRole('dialog', { name: 'nightly-backup-check' })
  await expect(opened).toContainText('every day 02:00 Los Angeles (05:00 here)')
  await expect(opened.getByRole('list', { name: 'Runs' }).getByRole('listitem').first()).toContainText('yesterday 05:00')
  await opened.getByRole('button', { name: 'Edit' }).click()
  const edit = page.getByRole('dialog', { name: 'Edit nightly-backup-check' })
  await expect(time(edit)).toHaveValue('02:00')
  await expect(edit.getByText('Los Angeles time (05:00 here)')).toBeVisible()
})

test('a session’s sheet has both times whole', async ({ browser }) => {
  const page = await open(browser, 'America/Los_Angeles')
  await page.evaluate(() => (location.hash = '#/d/demo/s/laptop~shop-api-ui'))
  const clock = page.getByRole('button', { name: /^Next run in 4 min: check-ci/ })
  await routeDrawn(clock)
  await clock.click()
  const block = page.getByRole('dialog', { name: 'Triggers' }).locator('[data-trigger="look-at-deploy"]')
  // Two hours from now: 01:30 on Tuesday there, 04:30 here.
  const words = block.getByText('once, Tue 01:30 Los Angeles (04:30 here)')
  await expect(words).toBeVisible()
  expect(await words.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
})

test('two zones whose clocks say the same: no city anywhere', async ({ browser }) => {
  const page = await open(browser, 'America/Toronto')
  await expect(row(page, 'nightly-backup-check')).toContainText(/every day 02:00(?! )/)
  const form = await newTimer(page, 'Water the plants')
  await expect(time(form)).toBeVisible()
  await expect(page.getByText(/Toronto|New York/)).toHaveCount(0)
})
