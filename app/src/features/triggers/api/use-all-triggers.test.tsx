import { renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { fakeHub } from '../test/hub'
import { timer } from '../test/timers'
import { useReadTriggers } from './use-triggers'

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

it('a computer paired before its hub: the index of sessions is the hub’s, whose sessions have the clock', async () => {
  fakeHub('laptop', { triggers: [timer('check-ci')], node: true })
  const hub = fakeHub('box', { triggers: [timer('check-ci')] })
  const { result } = renderHook(useReadTriggers, { wrapper: wrapper() })
  await waitFor(() => expect([...result.current.index.keys()]).toEqual([`${hub.id}/builder`]))
  expect(result.current.hubs.map((h) => h.daemon.name)).toEqual(['box'])
  expect(result.current.entries).toHaveLength(1)
})
