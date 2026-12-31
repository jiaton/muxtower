// Two windows of one browser share the drafts stored in it, each with a store of its own (a module loaded again).
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const KEY = 'muxtower.drafts'

/** A window: the store loaded anew. What it listens to is called by `hear`, so that each hears only what it is told. */
async function openWindow() {
  vi.resetModules()
  const heard: ((event: Event) => void)[] = []
  const listen = (type: string, listener: unknown) => void (type === 'storage' && heard.push(listener as (event: Event) => void))
  const spy = vi.spyOn(window, 'addEventListener').mockImplementation(listen)
  const { useDrafts } = await import('./store')
  spy.mockRestore()
  return {
    ...useDrafts.getState(),
    /** The event of another window's write. */
    hear: () => heard.forEach((listener) => listener(new StorageEvent('storage', { key: KEY }))),
    shown: (key: string) => ({ text: useDrafts.getState().drafts[key], quotes: useDrafts.getState().quotes[key]?.map((q) => q.text) }),
    store: useDrafts,
  }
}
type Window = Awaited<ReturnType<typeof openWindow>>

/** What a window opened now shows. */
const kept = async (key: string) => (await openWindow()).shown(key)

beforeEach(() => localStorage.clear())
afterEach(() => vi.restoreAllMocks())

/** Every way a window writes its drafts, none of them about session a. */
const WRITES: [string, (w: Window) => void][] = [
  ['another message is written', (w) => w.setDraft('d/b', 'and deploy')],
  ['another one is sent', (w) => w.setDraft('d/b', '')],
  ['something is quoted', (w) => w.addQuote('d/b', 'Pick a date')],
  ['a command is put in the box', (w) => w.fill('d/b', '!ls')],
  ['words land by voice', (w) => w.land('d/b')],
]

it.each(WRITES)('keeps a draft and its quotes when in the other window %s, which has not heard of them', async (_, write) => {
  const [here, other] = [await openWindow(), await openWindow()]
  here.setDraft('d/a', 'Plan the launch')
  here.addQuote('d/a', 'In May')
  write(other)
  expect(await kept('d/a')).toEqual({ text: 'Plan the launch', quotes: ['In May'] })
  here.setDraft('d/a', 'Plan the launch, please') // and goes on
  expect(await kept('d/a')).toEqual({ text: 'Plan the launch, please', quotes: ['In May'] })
})

it.each(WRITES)('does not bring back a draft sent here when in the other window %s', async (_, write) => {
  const here = await openWindow()
  here.setDraft('d/a', 'Plan the launch')
  const other = await openWindow() // it shows that draft too
  here.setDraft('d/a', '')
  write(other)
  expect((await kept('d/a')).text).toBeUndefined()
})

it('of one draft edited in both, the later wins, whole: its words and its quotes', async () => {
  const [here, other] = [await openWindow(), await openWindow()]
  here.setDraft('d/a', 'Plan the launch')
  here.addQuote('d/a', 'In May')
  other.setDraft('d/a', 'Plan the party') // a window that had not heard: the box there showed nothing else
  expect(await kept('d/a')).toEqual({ text: 'Plan the party', quotes: undefined })
  here.hear()
  expect(here.shown('d/a')).toEqual({ text: 'Plan the party', quotes: undefined })
})

it("shows the other window's drafts as it hears of them, and writes nothing for it", async () => {
  const [here, other] = [await openWindow(), await openWindow()]
  here.setDraft('d/a', 'Plan the launch')
  const wrote = vi.spyOn(Storage.prototype, 'setItem')
  other.hear()
  expect(other.shown('d/a').text).toBe('Plan the launch')
  expect(wrote).not.toHaveBeenCalled()
})

it('leaves a draft that did not change as it is, when it hears of another', async () => {
  const [here, other] = [await openWindow(), await openWindow()]
  here.addQuote('d/a', 'In May')
  const quotes = here.store.getState().quotes['d/a']
  other.hear()
  other.setDraft('d/b', 'and deploy')
  here.hear()
  expect(here.shown('d/b').text).toBe('and deploy')
  expect(here.store.getState().quotes['d/a']).toBe(quotes) // its cards are not drawn again
})

it('goes on by itself where the browser no longer stores (full): what is typed is not taken back', async () => {
  const here = await openWindow()
  here.setDraft('d/a', 'Plan')
  const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('full', 'QuotaExceededError')
  })
  here.setDraft('d/a', 'Plan the launch')
  here.setDraft('d/b', 'and deploy')
  here.hear()
  expect([here.shown('d/a').text, here.shown('d/b').text]).toEqual(['Plan the launch', 'and deploy'])
  full.mockRestore()
  here.setDraft('d/b', 'and deploy it') // room again: all of it is stored
  expect((await kept('d/a')).text).toBe('Plan the launch')
})

it('takes nothing it cannot read', async () => {
  const here = await openWindow()
  here.setDraft('d/a', 'Plan the launch')
  for (const text of ['{', 'null', '{"state":{"drafts":7},"version":2}', '{"state":{"drafts":{"d/a":"x"}},"version":99}']) {
    localStorage.setItem(KEY, text)
    here.hear()
    expect(here.shown('d/a').text).toBe('Plan the launch')
  }
})
