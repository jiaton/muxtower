// A pairing whose access is being ended from this device (Forget): what a refusal of its token means meanwhile, in
// this window and in another one.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Daemon } from './types'

const KEY = 'muxtower.daemons'
const hub: Daemon = { id: 'hub', name: 'hub', url: 'https://hub.example', token: 'hub-token' }
const box: Daemon = { id: 'box', name: 'box', url: 'https://box.example', token: 'box-token' }

async function openWindow() {
  vi.resetModules()
  const heard: ((event: Event) => void)[] = []
  const spy = vi.spyOn(window, 'addEventListener').mockImplementation((type: string, listener: unknown) => {
    if (type === 'storage') heard.push(listener as (event: Event) => void)
  })
  const store = await import('./store')
  spy.mockRestore()
  return {
    ...store.useDaemonsStore.getState(),
    ...store,
    hear: () => heard.forEach((listener) => listener(new StorageEvent('storage', { key: KEY }))),
    box: () => store.useDaemonsStore.getState().daemons.find((d) => d.id === 'box'),
  }
}

const stored = () => (JSON.parse(localStorage.getItem(KEY)!) as { state: { daemons: Daemon[] } }).state.daemons
const storedBox = () => stored().find((d) => d.id === 'box')

beforeEach(() => {
  vi.useFakeTimers()
  localStorage.setItem(KEY, JSON.stringify({ state: { daemons: [hub, box], pushPrompted: false }, version: 1 }))
})
afterEach(() => vi.useRealTimers())

describe('a token being ended', () => {
  it.each(['this window', 'the other one'])('refused, heard in %s: the pairing goes, and is never shown as removed', async (where) => {
    const [here, other] = [await openWindow(), await openWindow()]
    const shown: unknown[] = []
    other.useDaemonsStore.subscribe((s) => shown.push(s.daemons.find((d) => d.id === 'box')?.rejected))
    here.startEnding('box', 'box-token')
    other.hear()
    ;(where === 'this window' ? here : other).markRejected('box', 'box-token')
    here.hear()
    other.hear()
    expect(stored().map((d) => d.id)).toEqual(['hub'])
    expect([here.box(), other.box()]).toEqual([undefined, undefined])
    expect(shown).not.toContain(true)
  })

  it('its time over, as its window was closed: refused is shown as it is, and one that still works stays', async () => {
    const here = await openWindow()
    here.startEnding('box', 'box-token')
    vi.advanceTimersByTime(here.ENDING_MS)
    const later = await openWindow()
    expect(later.box()).toMatchObject({ token: 'box-token' })
    expect(later.box()?.rejected).toBeFalsy()
    later.markRejected('box', 'box-token')
    expect(storedBox()).toMatchObject({ token: 'box-token', rejected: true })
  })

  it('asked again: its time starts anew', async () => {
    const here = await openWindow()
    here.startEnding('box', 'box-token')
    vi.advanceTimersByTime(here.ENDING_MS - 1_000)
    here.startEnding('box', 'box-token')
    vi.advanceTimersByTime(here.ENDING_MS - 1_000)
    here.markRejected('box', 'box-token')
    expect(storedBox()).toBeUndefined()
  })

  it('taken back: a refusal is one again', async () => {
    const here = await openWindow()
    here.startEnding('box', 'box-token')
    here.stopEnding('box')
    here.markRejected('box', 'box-token')
    expect(storedBox()).toMatchObject({ rejected: true })
  })

  it('a pairing made anew meanwhile is none of it, whoever was told what when', async () => {
    const [here, other] = [await openWindow(), await openWindow()]
    here.startEnding('box', 'box-token')
    other.add({ name: 'box', url: box.url, token: 'new-token' })
    here.hear() // writes its own late changes once more
    expect(storedBox()).toMatchObject({ token: 'new-token' })
    expect(storedBox()?.ending).toBeUndefined()
    here.markRejected('box', 'box-token') // the late answer to the one before
    here.startEnding('box', 'box-token')
    expect(storedBox()?.ending).toBeUndefined()
    here.finishForget('box', 'box-token')
    expect(storedBox()).toMatchObject({ token: 'new-token' })
    here.markRejected('box', 'new-token')
    expect(storedBox()).toMatchObject({ token: 'new-token', rejected: true }) // its own refusal is no Forget
  })

  it('a mark of another token says nothing of this one, should a window have left it there', async () => {
    const ending = { token: 'box-token', at: Date.now() }
    const daemons = [hub, { ...box, token: 'new-token', ending }]
    localStorage.setItem(KEY, JSON.stringify({ state: { daemons, pushPrompted: false }, version: 1 }))
    const here = await openWindow()
    here.markRejected('box', 'new-token')
    expect(storedBox()).toMatchObject({ token: 'new-token', rejected: true })
  })

  it('another window’s write at the same moment does not bring it back on what came after', async () => {
    const here = await openWindow()
    here.startEnding('box', 'box-token')
    // As another window wrote it, from the list before.
    localStorage.setItem(KEY, JSON.stringify({ state: { daemons: [hub, { ...box, name: 'renamed' }], pushPrompted: false }, version: 1 }))
    here.hear()
    expect(storedBox()).toEqual({ ...box, name: 'renamed' })
  })
})
