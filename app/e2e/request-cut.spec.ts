// A request that is not all there to read is not approved from its row (`QuickApproval`): what lower tests cannot see is the
// text as it is really drawn, folding, and the rows round it keeping their place. The demo's `?prompt=permission&changes`.
import { expect, type Browser, type Page } from '@playwright/test'
import { openDemo, routeDrawn, test } from './demo'

type Request = { detail?: string | null; [field: string]: unknown }
const SHOTS = process.env.MUXTOWER_SHOTS // a folder: pictures of each kind are kept there
const SIZES = { 412: { width: 412, height: 915 }, 832: { width: 832, height: 838 } } as const
type Width = keyof typeof SIZES

const open = (browser: Browser, width: Width, place = '/', colorScheme: 'light' | 'dark' = 'light') =>
  openDemo(browser, `?prompt=permission&changes&sessions=40#${place}`, {
    viewport: SIZES[width],
    hasTouch: true,
    isMobile: true,
    colorScheme,
  })
const rowOf = (page: Page) => page.locator('[data-component="session list"] [data-row$="/shop-api"]').first()
let n = 0
/** Another request, its row in view. */
async function asks(page: Page, request: Request) {
  await change(page, { request_id: `cut-${++n}`, ...request })
  await rowOf(page).scrollIntoViewIfNeeded()
}
const change = (page: Page, request: Request | null) =>
  page.evaluate((to) => (window as unknown as { muxtowerChange: (to: unknown) => void }).muxtowerChange(to), request)
const parts = (page: Page) => {
  const row = rowOf(page)
  return {
    row,
    text: row.locator('[data-row-request]'),
    review: row.getByRole('button', { name: 'Open to review' }),
    approve: row.getByRole('button', { name: /^Yes/ }),
    deny: row.getByRole('button', { name: 'Deny' }),
  }
}
const lines = (count: number) => Array.from({ length: count }, (_, i) => `make step-${i + 1}`).join('\n')
/** As the daemon sends a long one: its first 4,000 characters, "…", and how many it left out. */
const AS_SENT = {
  detail: `npm run db:migrate -- --env=staging \\\n  --tables=orders,refunds,ledger \\\n${lines(400)}`.slice(0, 4000) + '…',
  detail_left_out: 1234,
}
const PATH = `/srv/made-up/clients/${'a-long-customer-name/'.repeat(2)}services/shop-api/src/payments/retry-policy.ts`

for (const width of [412, 832] as const)
  test.describe(`at ${width} px`, () => {
    test('approved in the row only where all of it stands there', async ({ browser }) => {
      const page = await open(browser, width)
      const { row, text, review, approve, deny } = parts(page)
      for (const [request, whole] of [
        [{ detail: lines(1) }, true],
        [{ detail: lines(4) }, true],
        [{ detail: lines(5) }, false],
        [{ detail: 'make a\n\n\nmake b' }, true],
        [{ detail: 'make a\n\n\n\nmake b' }, false],
        [{ detail: 'x'.repeat(600) }, false],
        [{ detail: 'Move it.\nKeep it.\nTest it.\nSay so...\nThen ship it.' }, false],
        [{ detail: 'word. '.repeat(300) }, false],
        [{ detail: PATH, tool_name: 'Edit' }, true],
        [{ detail: `${lines(1)}…` }, false],
        [{ detail: `${lines(1)}…`, detail_left_out: 1 }, false],
        [{ detail: null }, false],
      ] as const) {
        await asks(page, request)
        await expect(whole ? approve : review, JSON.stringify(request).slice(0, 80)).toBeVisible()
        await expect(whole ? review : approve).toHaveCount(0)
        await expect(deny).toBeEnabled()
        if (request.detail) {
          const shown = (await text.textContent())!
          if (whole) expect(shown).toBe(request.detail)
          else {
            // From its first letter on; where it stops, one ellipsis.
            expect(shown).toMatch(/[^.…\s]…$|\n…$/)
            expect(request.detail.startsWith(shown.slice(0, -1))).toBe(true)
            expect(await text.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(1) // the browser adds none
          }
          expect(await text.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0) // never cut at its side
          expect((await row.innerText()).split(shown.split('\n')[0]!).length).toBe(2) // it stands there once
        }
      }
    })

    test('a row is as tall with either button, and a long choice wraps inside it', async ({ browser }) => {
      const page = await open(browser, width)
      const { row, review, approve, deny } = parts(page)
      await asks(page, { detail: lines(2) })
      await expect(approve).toBeVisible()
      const before = (await row.boundingBox())!.height
      await asks(page, { detail: lines(2), detail_left_out: 9 })
      await expect(review).toBeVisible()
      expect((await row.boundingBox())!.height).toBe(before)
      const label = "Yes, and don't ask again for made-up-build commands in /srv/made-up/clients/a-long-customer-name/services/shop-api"
      await asks(page, { detail: lines(2), options: [{ key: '1', label }, { key: '2', label: 'No' }] }) // prettier-ignore
      await expect(approve).toHaveText(label)
      expect(await approve.evaluate((el) => [el.scrollWidth - el.clientWidth, el.scrollHeight - el.clientHeight])).toEqual([0, 0])
      await expect(deny).toBeInViewport({ ratio: 1 })
    })

    test('opened to review: it is in front, whole, over a draft that stays; Enter approves nothing', async ({ browser }) => {
      const page = await open(browser, width, '/d/demo/s/shop-api')
      await change(page, null)
      const box = page.getByRole('textbox', { name: 'Message the agent' })
      await box.fill('a made-up draft')
      const detail = `${lines(30)}\nmake the-last-one`
      await change(page, { request_id: 'long', detail })
      const sheet = page.getByRole('region', { name: 'Needs you' })
      await expect(sheet).toBeHidden()
      await page.evaluate(() => (location.hash = '#/'))
      await expect(rowOf(page)).toBeVisible()
      await rowOf(page).scrollIntoViewIfNeeded()
      await parts(page).review.tap()
      await routeDrawn(sheet)
      await expect(sheet.getByText('make step-1', { exact: false }).first()).toBeInViewport()
      expect(page.url()).not.toContain('long')
      await page.keyboard.press('Enter')
      await page.waitForTimeout(300)
      await expect(sheet).toBeVisible()
      await change(page, null)
      await expect(box).toHaveValue('a made-up draft')
    })

    test('opened, it starts at its first line, also in the place of one that was scrolled; what is missing is said where it was', async ({
      browser,
    }) => {
      const page = await open(browser, width)
      await asks(page, AS_SENT)
      await parts(page).review.tap()
      const sheet = page.getByRole('region', { name: 'Needs you' })
      await routeDrawn(sheet)
      const box = sheet.locator('pre')
      const body = sheet.locator('.overflow-y-auto')
      const at = async () => [await box.evaluate((el) => el.scrollTop), await body.evaluate((el) => el.scrollTop)]
      await expect(box).toContainText(/^npm run db:migrate/)
      expect(await at()).toEqual([0, 0])
      const mark = box.getByText('1,234 characters not shown')
      await expect(mark).not.toBeInViewport()
      await box.evaluate((el) => (el.scrollTop = el.scrollHeight))
      await expect(mark).toBeInViewport({ ratio: 1 })
      await body.evaluate((el) => (el.scrollTop = 60))
      expect((await at()).every((top) => top > 0)).toBe(true)
      await change(page, { ...AS_SENT, request_id: 'the-next', detail: `make next\n${AS_SENT.detail}` })
      await expect(box).toContainText(/^make next/)
      expect(await at()).toEqual([0, 0])
    })

    test('replaced in the moment of the tap: nothing is approved, and the new one is asked', async ({ browser }) => {
      const page = await open(browser, width)
      await asks(page, { detail: lines(9) })
      await parts(page).review.evaluate((el: HTMLElement, next) => {
        ;(window as unknown as { muxtowerChange: (to: unknown) => void }).muxtowerChange(next)
        el.click()
      }, { request_id: 'next', detail: 'make another-one' }) // prettier-ignore
      const sheet = page.getByRole('region', { name: 'Needs you' })
      await routeDrawn(sheet)
      await expect(sheet.getByText('make another-one')).toBeVisible()
    })

    test('the rows in view keep their place as a request above them comes, grows and goes', async ({ browser }) => {
      const page = await open(browser, width)
      await asks(page, { detail: lines(1) })
      const scroller = page.locator('[data-component="session list"] .overflow-y-auto').first()
      const first = async () =>
        scroller.evaluate((box) => {
          const view = box.getBoundingClientRect().top + 60 // under a header that sticks
          const at = [...box.querySelectorAll<HTMLElement>('[data-row]')].find((r) => r.getBoundingClientRect().top > view)!
          return { row: at.dataset.row, top: at.getBoundingClientRect().top }
        })
      await scroller.evaluate((box) => {
        const row = box.querySelector<HTMLElement>('[data-row$="/shop-api"]')!
        box.scrollTop += row.getBoundingClientRect().bottom - box.getBoundingClientRect().top + 200
      })
      await page.waitForTimeout(700)
      const before = await first()
      for (const request of [{ detail: lines(4) }, { detail: lines(9) }, { detail: null }, null, { detail: lines(1) }]) {
        await change(page, request && { request_id: `place-${++n}`, ...request })
        await page.waitForTimeout(400)
        const after = await first()
        expect(after.row).toBe(before.row)
        expect(Math.abs(after.top - before.top)).toBeLessThanOrEqual(1)
      }
      await scroller.evaluate((box) => (box.scrollTop = 0))
      for (const request of [{ detail: lines(9) }, null, { detail: lines(1) }]) {
        await change(page, request && { request_id: `top-${++n}`, ...request })
        await page.waitForTimeout(400)
        expect(await scroller.evaluate((box) => box.scrollTop)).toBe(0) // what needs the owner is seen there
      }
    })

    for (const scheme of ['light', 'dark'] as const)
      test(`pictures, ${scheme}`, async ({ browser }) => {
        test.skip(!SHOTS, 'MUXTOWER_SHOTS: a folder for them')
        const page = await open(browser, width, '/', scheme)
        const keep = (name: string) => page.screenshot({ path: `${SHOTS}/${name}-${width}-${scheme}.png`, animations: 'disabled' })
        const plan =
          '## Retry failed payments\n\n1. Move the retry policy to its own module.\n2. Keep the idempotency key across attempts.\n3. Add tests for a declined card.\n4. Write it down in the docs.'
        for (const [name, request] of [
          ['short', { detail: 'npm test -- payments' }],
          ['three-lines', { detail: 'npm run lint\nnpm test -- payments --reporter=verbose\nnpm run build' }],
          ['too-long', AS_SENT],
          [
            'plan',
            {
              state: 'plan_review',
              tool_name: null,
              detail: plan,
              options: [
                { key: '1', label: 'Yes, and use auto mode' },
                { key: '2', label: 'Yes, manually approve edits' },
              ],
            },
          ],
        ] as const) {
          await asks(page, request)
          await expect(parts(page).deny).toBeEnabled()
          await page.waitForTimeout(400)
          await keep(name)
        }
        await change(page, { request_id: 'sheet', ...AS_SENT })
        await parts(page).review.tap()
        await routeDrawn(page.getByRole('region', { name: 'Needs you' }))
        await page.waitForTimeout(600)
        await keep('opened')
      })
  })

// Not always the folded one is narrower: unfolded, the list is a column beside the session.
test('a line too many at one width fits at the other: folding takes approve away and brings it back', async ({ browser }) => {
  const page = await open(browser, 412)
  const { text, review, approve } = parts(page)
  const width = (await asks(page, { detail: 'x' }), await text.evaluate((el) => el.clientWidth))
  await page.setViewportSize(SIZES[832])
  await page.waitForTimeout(300)
  const unfolded = await text.evaluate((el) => el.clientWidth)
  test.info().annotations.push({ type: 'the text, folded and unfolded', description: `${width} and ${unfolded} px` })
  const [narrow, wide] = unfolded > width ? [SIZES[412], SIZES[832]] : [SIZES[832], SIZES[412]]
  await page.setViewportSize(narrow)
  await asks(page, { detail: 'x' })
  // As many letters as just no longer fit where it is narrower.
  const detail = await text.evaluate((el) => {
    const was = el.textContent
    let letters = 50
    for (; el.scrollHeight <= el.clientHeight + 4 && letters < 2000; letters++) el.textContent = 'x'.repeat(letters)
    el.textContent = was
    return 'x'.repeat(letters)
  })
  await asks(page, { detail })
  await expect(review).toBeVisible()
  await page.setViewportSize(wide)
  await expect(approve).toBeVisible()
  await page.setViewportSize(narrow)
  await expect(review).toBeVisible()
})
