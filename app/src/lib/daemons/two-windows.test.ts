// Two windows of one browser share what is stored, each with a store of its own (a module loaded again).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Daemon } from './types'

const KEY = 'muxtower.daemons'
const hub: Daemon = { id: 'hub', name: 'hub', url: 'https://hub.example', token: 'hub-token' }
const old: Daemon = { id: 'old', name: 'old-box', url: 'https://old.example', token: 'old-token' }

/** A window: the store loaded anew. What it listens to is called by `tell`, so that each hears only what it is told. */
async function openWindow() {
  vi.resetModules()
  const heard: [string, (event: Event) => void][] = []
  const listen = (type: string, listener: unknown) => void heard.push([type, listener as (event: Event) => void])
  const spies = [window, document].map((target) => vi.spyOn(target, 'addEventListener').mockImplementation(listen))
  const { useDaemonsStore, markRejected } = await import('./store')
  spies.forEach((spy) => spy.mockRestore())
  const drafts = await import('../attachment-drafts')
  const tell = (event: Event) => heard.forEach(([type, listener]) => type === event.type && listener(event))
  return {
    ...useDaemonsStore.getState(),
    markRejected,
    drafts,
    tell,
    /** The event of another window's write. */
    hear: () => tell(new StorageEvent('storage', { key: KEY })),
    list: () => useDaemonsStore.getState().daemons,
    store: useDaemonsStore,
  }
}
type Window = Awaited<ReturnType<typeof openWindow>>

const stored = () => (JSON.parse(localStorage.getItem(KEY)!) as { state: { daemons: Daemon[] } }).state.daemons
const urls = () => stored().map((d) => d.url)

/** Every way a window writes the list, none of them about the pairing the other window added or removed. */
const WRITES: [string, (w: Window) => void][] = [
  ['the hub hands over its computers', (w) => w.setDirect('hub', [{ node: 'laptop', url: 'https://laptop.example', token: 'direct' }])],
  ['a token is rejected', (w) => w.markRejected('hub')],
  ['a daemon is renamed', (w) => w.update('hub', { name: 'renamed' })],
  ['another one is paired', (w) => w.add({ name: 'other', url: 'https://other.example', token: 'other-token' })],
  ['one is forgotten', (w) => w.remove('nothing')],
  ['the notification question is answered', (w) => w.setPushPrompted()],
]

/** A list written whole by a window that knows no better, as every one did before. */
const store = (daemons: unknown, version = 1) =>
  localStorage.setItem(KEY, JSON.stringify({ state: { daemons, pushPrompted: false }, version }))

beforeEach(() => store([hub, old]))
afterEach(() => vi.useRealTimers())

describe.each(WRITES)('in the other window, %s', (_, write) => {
  it('a pairing just added is kept', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.add({ name: 'new-box', url: 'https://new.example', token: 'new-token' })
    expect(urls()).toContain('https://new.example')
    write(other)
    expect(urls()).toContain('https://new.example')
  })

  it('a pairing just forgotten does not come back, nor its token', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.remove('old')
    expect(urls()).not.toContain('https://old.example')
    write(other)
    expect(urls()).not.toContain('https://old.example')
    expect(localStorage.getItem(KEY)).not.toContain('old-token')
  })
})

const fresh = { name: 'new-box', url: 'https://new.example', token: 'new-token' }
const laptop = { node: 'laptop', url: 'https://laptop.example', token: 'direct' }

describe('taking over', () => {
  it('shows another window’s change at once, and leaves what did not change as it is', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    const [known] = other.list()
    const before = other.list()
    other.hear()
    expect(other.list()).toBe(before)
    here.add(fresh)
    here.remove('old')
    other.hear()
    expect(other.list().map((d) => d.name)).toEqual(['hub', 'new-box'])
    expect(other.list()[0]).toBe(known)
  })

  it.each([
    ['forgotten', (w: Window) => w.remove('old')],
    ['paired again', (w: Window) => w.add({ ...old, token: 'paired-again' })],
    ['refused', (w: Window) => w.markRejected('old')],
  ])('a pairing %s in the other window takes its upload drafts here, and only its own', async (_, change) => {
    const [here, other] = [await openWindow(), await openWindow()]
    for (const key of ['hub/one', 'old/one']) other.drafts.saveAttachments(key, { ...other.drafts.emptyDraft(), notice: 'kept' })
    change(here)
    other.hear()
    expect(other.drafts.attachmentDraft('hub/one')).toBeDefined()
    expect(other.drafts.attachmentDraft('old/one')).toBeUndefined()
  })

  it('a frozen window, told of nothing, takes over once it is back', async () => {
    const [here, frozen] = [await openWindow(), await openWindow()]
    here.add(fresh)
    here.remove('old')
    frozen.tell(new Event('focus'))
    expect(frozen.list().map((d) => d.name)).toEqual(['hub', 'new-box'])
  })

  it('a 401 for the token before is not held against the one paired since', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.add({ ...hub, token: 'paired-again' })
    other.markRejected('hub')
    expect(stored()[0]).toMatchObject({ token: 'paired-again', rejected: false })
    other.markRejected('hub', 'hub-token')
    expect(stored()[0]!.rejected).toBe(false)
    other.markRejected('hub', 'paired-again')
    expect(stored()[0]!.rejected).toBe(true)
  })
})

describe('a hub forgotten', () => {
  it('takes its computers with it in the other window, and an answer still on its way does not bring them back', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.setDirect('hub', [laptop])
    other.hear()
    expect(other.list()).toHaveLength(3)
    here.remove('hub')
    other.setDirect('hub', [laptop]) // before it has heard
    expect(stored().map((d) => d.id)).toEqual(['old'])
    expect(other.list().map((d) => d.id)).toEqual(['old'])
  })
})

describe('written back by a window that did not know', () => {
  it('what was forgotten is dropped again, with one write', async () => {
    const here = await openWindow()
    here.remove('old')
    store([hub, old])
    const writes = vi.spyOn(Storage.prototype, 'setItem')
    here.hear()
    here.hear()
    expect(writes).toHaveBeenCalledTimes(1)
    writes.mockRestore()
    expect(localStorage.getItem(KEY)).not.toContain('old-token')
  })

  it('a computer reached through a hub may come back with the same token', async () => {
    const here = await openWindow()
    here.setDirect('hub', [laptop])
    here.setDirect('hub', [])
    here.setDirect('hub', [laptop])
    here.hear()
    expect(urls()).toContain(laptop.url)
    here.remove('hub~laptop')
    here.setDirect('hub', [laptop])
    here.hear()
    expect(urls()).toContain(laptop.url)
  })

  it('the page’s own daemon, not paired, may come back', async () => {
    const own = { id: 'own', name: 'own', url: 'https://own.example', token: null }
    store([hub, own])
    const here = await openWindow()
    here.remove('own')
    store([hub, own])
    here.hear()
    expect(here.list().map((d) => d.id)).toEqual(['hub', 'own'])
  })

  it.each([
    ['one token shared by every device', {}],
    ['a token preset by the deployment', { preset: true }],
  ])('paired again with the same token (%s), it stays', async (_, more) => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.remove('old')
    other.hear()
    const again = other.add({ name: old.name, url: old.url, token: old.token, ...more })
    here.hear()
    expect(again.id).not.toBe('old')
    expect(here.list().map((d) => d.id)).toEqual(['hub', again.id])
    expect(urls()).toContain(old.url)
  })
})

describe('two writes at the same moment', () => {
  it('an addition dropped by the other write is written once more, then what is stored counts', async () => {
    const here = await openWindow()
    here.add(fresh)
    store([hub, old])
    here.hear()
    expect(urls()).toContain(fresh.url)
    store([hub, old])
    here.hear()
    expect(urls()).not.toContain(fresh.url)
    expect(here.list()).toHaveLength(2)
  })

  it('nothing is written again where nothing was dropped, with what the other window changed left as it is', async () => {
    const here = await openWindow()
    here.add(fresh)
    here.add({ name: 'own', url: 'https://own.example', token: null })
    here.update('old', { name: 'renamed' })
    store(stored().map((d) => (d.url === fresh.url ? { ...d, streamAuth: 'cookie' } : d)))
    const text = localStorage.getItem(KEY)
    const writes = vi.spyOn(Storage.prototype, 'setItem')
    here.hear()
    expect(writes).not.toHaveBeenCalled()
    writes.mockRestore()
    expect(localStorage.getItem(KEY)).toBe(text)
  })

  it('not after two seconds, though no timer ran meanwhile', async () => {
    vi.useFakeTimers()
    const here = await openWindow()
    here.add(fresh)
    store([hub, old])
    vi.setSystemTime(Date.now() + 2_000)
    here.hear()
    expect(urls()).not.toContain(fresh.url)
  })

  it('a changed name is written once more, but never brings its pairing back', async () => {
    const here = await openWindow()
    here.update('old', { name: 'renamed' })
    store([hub, old])
    here.hear()
    expect(stored()[1]!.name).toBe('renamed')
    here.update('old', { name: 'again' })
    store([hub])
    here.hear()
    expect(urls()).toEqual([hub.url])
  })

  it('what was added and forgotten here stays forgotten', async () => {
    const here = await openWindow()
    const { id } = here.add(fresh)
    const both = stored()
    here.remove(id)
    store(both)
    here.hear()
    expect(urls()).toEqual([hub.url, old.url])
  })

  it('one address paired in both windows is one pairing', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.add(fresh)
    store([hub, old])
    other.add({ ...fresh, token: 'other-token' })
    for (let i = 0; i < 5; i++) {
      here.hear()
      other.hear()
    }
    expect(urls().filter((url) => url === fresh.url)).toHaveLength(1)
    expect(here.list()).toEqual(stored())
    expect(other.list()).toEqual(stored())
  })
})

describe('what is stored', () => {
  it('missing, cleared by the browser or unreadable, forgets nothing: the open window keeps its list and writes it back', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    for (const text of [null, '{"state":{"daemons":[{"token":"cut-tok', '[]', '{"state":{"daemons":{}},"version":1}']) {
      store([hub, old])
      const here = await openWindow()
      if (text === null) localStorage.clear()
      else localStorage.setItem(KEY, text)
      here.tell(new StorageEvent('storage', { key: null }))
      here.hear()
      expect(here.list()).toHaveLength(2)
      here.update('hub', { name: 'renamed' })
      expect(urls()).toEqual([hub.url, old.url])
    }
    expect(log).not.toHaveBeenCalled()
    log.mockRestore()
  })

  it('written by another version: the pairings it can read, with what it does not know of them, written as version 1', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    store([{ ...hub, later: { a: 1 } }, null, { id: 7 }, old], 9)
    const here = await openWindow()
    expect(here.list().map((d) => d.id)).toEqual(['hub', 'old'])
    here.update('hub', { name: 'renamed' })
    expect(JSON.parse(localStorage.getItem(KEY)!)).toEqual({
      state: { daemons: [{ ...hub, name: 'renamed', later: { a: 1 } }, old], pushPrompted: false },
      version: 1,
    })
    expect(JSON.stringify(log.mock.calls)).not.toContain('token')
    log.mockRestore()
  })

  it('refused by the browser (full): this window goes on with its own list', async () => {
    const here = await openWindow()
    const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full')
    })
    expect(() => here.add(fresh)).toThrow('full')
    here.hear()
    expect(here.list()).toHaveLength(3)
    full.mockRestore()
    here.update('hub', { name: 'renamed' })
    expect(urls()).toContain(fresh.url)
  })

  it('by one window alone is the same text as ever', async () => {
    localStorage.clear()
    const texts: string[] = []
    const kept = () => texts.push(localStorage.getItem(KEY)!.replaceAll(first.id, 'ID'))
    let here = await openWindow()
    const first = here.add({ name: 'hub', followName: true, url: 'https://hub.example/', token: null })
    kept()
    here.add({ name: 'hub', url: 'https://hub.example', token: 't1' })
    kept()
    here.update(first.id, { pushSubscriptionId: 'p1', pushDone: true })
    kept()
    here.update(first.id, { pushSubscriptionId: undefined })
    here.setDirect(first.id, [laptop])
    kept()
    here.add({ name: 'mine', url: laptop.url, token: 't2' }) // its first entry at that address, as ever
    kept()
    here.markRejected(first.id)
    kept()
    here = await openWindow()
    here.remove(first.id)
    here.setPushPrompted()
    kept()
    expect(texts).toMatchInlineSnapshot(`
      [
        "{"state":{"daemons":[{"name":"hub","followName":true,"url":"https://hub.example","token":null,"id":"ID"}],"pushPrompted":false},"version":1}",
        "{"state":{"daemons":[{"name":"hub","followName":true,"url":"https://hub.example","token":"t1","id":"ID","rejected":false}],"pushPrompted":false},"version":1}",
        "{"state":{"daemons":[{"name":"hub","followName":true,"url":"https://hub.example","token":"t1","id":"ID","rejected":false,"pushSubscriptionId":"p1","pushDone":true}],"pushPrompted":false},"version":1}",
        "{"state":{"daemons":[{"name":"hub","followName":true,"url":"https://hub.example","token":"t1","id":"ID","rejected":false,"pushDone":true},{"id":"ID~laptop","name":"laptop","url":"https://laptop.example","token":"direct","via":"ID","node":"laptop","rejected":false}],"pushPrompted":false},"version":1}",
        "{"state":{"daemons":[{"name":"hub","followName":true,"url":"https://hub.example","token":"t1","id":"ID","rejected":false,"pushDone":true},{"id":"ID~laptop","name":"mine","url":"https://laptop.example","token":"t2","via":"ID","node":"laptop","rejected":false}],"pushPrompted":false},"version":1}",
        "{"state":{"daemons":[{"name":"hub","followName":true,"url":"https://hub.example","token":"t1","id":"ID","rejected":true,"pushDone":true},{"id":"ID~laptop","name":"mine","url":"https://laptop.example","token":"t2","via":"ID","node":"laptop","rejected":false}],"pushPrompted":false},"version":1}",
        "{"state":{"daemons":[],"pushPrompted":true},"version":1}",
      ]
    `)
  })
})
