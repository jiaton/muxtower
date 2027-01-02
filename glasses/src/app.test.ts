import { expect, it } from 'vitest'
import { GlassesApp } from './app'
import type { HubConfig } from './hub/config'
import type { Session } from './hub/types'
import type { GlassesPort } from './platform/port'
import { current, initialNav, requestOf } from './state/model'
import { createAppStore } from './state/store'
import { session, waiting } from './test/fixtures'

it('a list without the request ends the choice begun for it', () => {
  const store = createAppStore()
  const asks = waiting('a', '2026-10-18T11:00:00Z')
  const nav = {
    ...initialNav(),
    stack: [{ screen: 'session' as const, id: 'a' }],
    armed: { session: 'a', option: 'allow', request: requestOf(asks)! },
  }
  store.setState({ loaded: true, sessions: [asks], nav })
  const config = { url: 'https://hub.test', gate: { headers: {} } } as unknown as HubConfig
  const app = new GlassesApp({} as GlassesPort, config, store) as unknown as { applySessions: (list: Session[]) => void }
  app.applySessions([{ ...asks, updated_at: '2026-10-18T11:59:00Z' }])
  expect(store.getState().nav.armed).not.toBeNull()
  app.applySessions([session('a')])
  expect(store.getState().nav.armed).toBeNull()
  expect(current(store.getState().nav)).toEqual({ screen: 'session', id: 'a' })
})

it('another request in the place of the one on screen is said in the footer', () => {
  const store = createAppStore()
  const asks = waiting('a', '2026-10-18T11:00:00Z')
  store.setState({ loaded: true, sessions: [asks], nav: { ...initialNav(), stack: [{ screen: 'session', id: 'a' }] } })
  const config = { url: 'https://hub.test', gate: { headers: {} } } as unknown as HubConfig
  const app = new GlassesApp({} as GlassesPort, config, store) as unknown as { applySessions: (list: Session[]) => void }
  app.applySessions([asks])
  expect(store.getState().notice).toBeNull()
  app.applySessions([{ ...asks, pending: { ...asks.pending!, detail: 'make release' } }])
  expect(store.getState().notice).toBe('The request changed')
})
