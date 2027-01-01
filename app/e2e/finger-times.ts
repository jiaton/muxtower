import type { Browser, Page, TestInfo } from '@playwright/test'

// What a swipe test's finger did, as the page heard it: whether a swipe counts hangs on how fast it was and how long it
// stood before it lifted, and on a busy machine the moves come later than the test meant them.

type Heard = { type: string; at: number; x: number; y: number }
type Kept = { fingerTimes?: Heard[] }

/** From the page's next load on, keeps each touch with the event's own time. Before the page is opened. */
export const keepFingerTimes = (page: Page) =>
  page.addInitScript(() => {
    const heard: Heard[] = ((window as unknown as Kept).fingerTimes = [])
    for (const type of ['touchstart', 'touchmove', 'touchend', 'touchcancel'])
      addEventListener(
        type,
        (e) => {
          const touch = (e as TouchEvent).changedTouches[0]
          heard.push({ type, at: e.timeStamp, x: touch?.clientX ?? NaN, y: touch?.clientY ?? NaN })
        },
        { capture: true, passive: true },
      )
  })

/** One line for each press: where it began, each move and the lift (ms after the event before it, px from the press). */
export function fingerLines(heard: Heard[]): string[] {
  const lines: string[] = []
  let from: Heard | undefined
  let last: Heard | undefined
  for (const e of heard) {
    if (e.type === 'touchstart' || !from || !last) {
      lines.push(`${e.type} at ${Math.round(e.x)}, ${Math.round(e.y)}`)
      from = e
    } else {
      const what = { touchmove: '', touchend: 'lifted ', touchcancel: 'taken away ' }[e.type] ?? ''
      // The lift's place too: the browser tells no move of a finger that hardly left where it pressed.
      lines[lines.length - 1] += ` | ${what}+${Math.round(e.at - last.at)} ms ${Math.round(e.x - from.x)}, ${Math.round(e.y - from.y)}`
    }
    last = e
  }
  return lines
}

/** After a test that failed: says what the finger did in each page still open. For `test.afterEach`. */
export async function tellFingerTimes(browser: Browser, info: TestInfo) {
  if (info.status === info.expectedStatus) return
  for (const page of browser.contexts().flatMap((context) => context.pages())) {
    const late = new Promise<undefined>((done) => setTimeout(done, 3000)) // a page that answers no more
    const heard = await Promise.race([page.evaluate(() => (window as unknown as Kept).fingerTimes).catch(() => undefined), late])
    const told = heard ? fingerLines(heard).join('\n') || 'no touch was heard' : 'the page does not say'
    console.log(`The finger in "${info.title}":\n${told}`)
    await info.attach('finger times', { body: told, contentType: 'text/plain' })
  }
}
