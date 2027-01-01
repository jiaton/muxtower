import { renderHook } from '@testing-library/react'
import { act } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { markRejected, useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey, queryClient } from '@/lib/query'
import { useDaemonStreams } from './streams'

vi.mock('./stream', () => ({
  DaemonStream: class {
    start() {}
    stop() {}
    subscribe() {}
  },
}))

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  queryClient.clear()
})
afterEach(() => useDaemonsStore.setState({ daemons: [] }))

/** A daemon this page knows the device's name and the devices of. */
function known() {
  const { id } = useDaemonsStore.getState().add({ name: 'box', url: 'http://box.test', token: 'old' })
  const page = renderHook(() => useDaemonStreams())
  queryClient.setQueryData(daemonKey(id, 'me'), { token_name: 'Phone' })
  queryClient.setQueryData(daemonKey(id, 'devices'), [])
  queryClient.setQueryData(daemonKey(id, 'sessions'), [])
  const asksAgain = () => ['me', 'devices', 'sessions'].filter((what) => queryClient.getQueryState(daemonKey(id, what))?.isInvalidated)
  return { id, asksAgain, ...page }
}
const pairAnew = () => act(() => void useDaemonsStore.getState().add({ name: 'box', url: 'http://box.test', token: 'new' }))

it.each(['while it is used', 'after it was refused'])('paired anew %s: who this device is, and the devices, are read again', (when) => {
  const { id, asksAgain, unmount } = known()
  if (when === 'after it was refused') act(() => markRejected(id, 'old'))
  expect(asksAgain()).toEqual([])
  pairAnew()
  expect(asksAgain()).toEqual(['me', 'devices'])
  unmount()
})

it('another change of the pairing asks nothing again', () => {
  const { id, asksAgain, unmount } = known()
  act(() => useDaemonsStore.getState().update(id, { name: 'renamed', streamAuth: 'subprotocol' }))
  expect(asksAgain()).toEqual([])
  unmount()
})
