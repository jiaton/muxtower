import type { Page } from '@playwright/test'

/** The answers the list is laid out by (`which`) wait until a `let-in` event, fail from then on (`then: 'fail'`), or never come. The
 *  demo answers in the page, by a `fetch` it sets: this one stands before it. */
export async function holdBack(page: Page, { which = 'project-order|chip-groups', then = 'answer' } = {}) {
  await page.addInitScript(
    ([which, then]) => {
      const native = window.fetch
      let answer: typeof fetch | null = null
      const known = new Promise<void>((done) => addEventListener('let-in', () => done(), { once: true }))
      const held: typeof fetch = async (...asked) => {
        const url = asked[0] instanceof Request ? asked[0].url : String(asked[0])
        if (new RegExp(`/v1/(${which})$`).test(url)) {
          if (then === 'fail') throw new TypeError('Failed to fetch')
          await known
        }
        return answer!(...asked)
      }
      // What the demo falls back on is the browser's own, read before it sets its.
      Object.defineProperty(window, 'fetch', { get: () => (answer ? held : native), set: (f: typeof fetch) => void (answer = f) })
    },
    [which, then] as const,
  )
}
