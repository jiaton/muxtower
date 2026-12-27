// A hub that goes away and comes back while its computer is reached directly (`lib/daemons/fallback.ts`): the list the
// reader scrolled stays at what they read, and the session tabs where they are.
import { expect, test, type Page } from '@playwright/test'
import { openDemo } from './demo'

const LIST = '[data-component="session list"]'
const AWAY = 'https://laptop.demo.invalid'

/** From here `muxtowerHub(false)` takes the hub away, as its restart does, and `muxtowerHub(true)` brings it back. */
const hubCanGo = (page: Page) =>
  page.evaluate(async (direct) => {
    const { useDaemonsStore } = await import('/src/lib/daemons/store.ts' as string)
    const { useFallback } = await import('/src/lib/daemons/fallback.ts' as string)
    const real = window.fetch
    let away = false
    window.fetch = (input, init) => {
      const request = new Request(input, init)
      return away && !request.url.startsWith(direct) ? Promise.reject(new TypeError('Failed to fetch')) : real(request)
    }
    const [hub] = useDaemonsStore.getState().daemons
    const laptop = { id: `${hub.id}~laptop`, name: 'laptop', url: direct, token: 'demo-direct', via: hub.id, node: 'laptop' }
    useDaemonsStore.setState({ daemons: [hub, laptop] })
    Object.assign(window, {
      muxtowerHub: (there: boolean) => {
        away = !there
        useFallback.getState().setDown(hub.id, away)
      },
    })
  }, AWAY)
const hub = (page: Page, there: boolean) =>
  page.evaluate((t) => (window as never as { muxtowerHub: (t: boolean) => void }).muxtowerHub(t), there)

/** Where the first row in full view stands, and each tab. */
const places = (page: Page, row?: string) =>
  page.evaluate(
    ([list, id]) => {
      const box = document.querySelector(`${list} .overflow-y-auto`)!.getBoundingClientRect()
      const rows = [...document.querySelectorAll<HTMLElement>(`${list} [data-row]`)]
      const at = rows.find((r) => (id ? r.dataset.row === id : r.getBoundingClientRect().top > box.top + 60))
      const tabs = [...document.querySelectorAll<HTMLElement>('[data-tab-id]')]
      return {
        row: at?.dataset.row,
        top: at && Math.round(at.getBoundingClientRect().top),
        tabs: tabs.map((t) => `${t.dataset.tabId} ${Math.round(t.getBoundingClientRect().left)}`),
      }
    },
    [LIST, row] as const,
  )

test('a scrolled list and the tabs stay where they are while the hub is away and once it is back', async ({ page }) => {
  await page.setViewportSize({ width: 1180, height: 700 })
  await openDemo(page, '?pins&sessions=60#/d/demo/s/docs')
  await expect(page.locator('[data-tab-id]')).toHaveCount(7)
  await hubCanGo(page)
  await page.locator(`${LIST} [data-row]`).first().hover()
  await page.mouse.wheel(0, 700)
  await page.waitForTimeout(500)
  const before = await places(page)
  const direct = page.locator(`${LIST} [data-row^="demo~laptop/"]`)
  await hub(page, false)
  await expect(direct).not.toHaveCount(0) // its computer's own list has come
  await page.waitForTimeout(500)
  expect(await places(page, before.row)).toEqual(before)
  await hub(page, true)
  await expect(direct).toHaveCount(0)
  await page.waitForTimeout(500)
  expect(await places(page, before.row)).toEqual(before)
})
