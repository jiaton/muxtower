import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { dropPush } from './use-push'

const done: string[] = []
let held: { unsubscribe: () => Promise<boolean> } | null
let whileLooking: () => void

beforeEach(() => {
  done.length = 0
  whileLooking = () => undefined
  held = { unsubscribe: async () => (done.push('unsubscribed'), (held = null), true) }
  const registration = {
    pushManager: { getSubscription: async () => (whileLooking(), held) },
    unregister: async () => (done.push('unregistered'), true),
  }
  vi.stubGlobal('isSecureContext', true)
  vi.stubGlobal('PushManager', class {})
  vi.stubGlobal('Notification', class {})
  const getRegistration = async (scope: string) => (scope.endsWith('/push/box/') ? registration : undefined)
  Object.defineProperty(navigator, 'serviceWorker', { value: { getRegistration }, configurable: true })
  useDaemonsStore.setState({ daemons: [{ id: 'box', name: 'box', url: 'https://box.example', token: 'old' }] })
})
afterEach(() => {
  vi.unstubAllGlobals()
  Reflect.deleteProperty(navigator, 'serviceWorker')
})

it('a pairing that goes takes its push in this browser with it; asked twice, it is done once', async () => {
  await dropPush('box', 'old')
  await dropPush('box', 'old')
  expect(done[0]).toBe('unsubscribed')
  expect(done.filter((what) => what === 'unsubscribed')).toHaveLength(1)
})

it('not once it is paired anew, which has the same id: looked at just before', async () => {
  whileLooking = () => useDaemonsStore.getState().add({ name: 'box', url: 'https://box.example', token: 'new' })
  await dropPush('box', 'old')
  expect(done).toEqual([])
})

it('a pairing already gone from the list still loses it', async () => {
  useDaemonsStore.getState().remove('box')
  await dropPush('box', 'old')
  expect(done).toEqual(['unsubscribed', 'unregistered'])
})
