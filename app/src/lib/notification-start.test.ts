import { afterEach, beforeEach, expect, it } from 'vitest'
import { dropNotificationStart, notificationStart, readNotificationStart } from './notification-start'

beforeEach(dropNotificationStart)
afterEach(() => history.replaceState(null, '', '/'))

it.each([
  ['/d/hub/s/one?from=notification', '/', '/d/hub/s/one'],
  ['/d/hub/s/one?q=a%20b&from=notification&x#end', '/', '/d/hub/s/one?q=a%20b&x#end'],
  ['/app/d/hub/s/one?from=notification', '/app/', '/app/d/hub/s/one'],
])('taken out of a session’s address, all else in it as it was: %s', (address, base, left) => {
  history.replaceState({ kept: 1 }, '', address)
  const entries = history.length
  readNotificationStart(base)
  expect(location.pathname + location.search + location.hash).toBe(left)
  expect(history.state).toEqual({ kept: 1 })
  expect(history.length).toBe(entries)
  expect(notificationStart()).toMatchObject({ daemonId: 'hub', sessionId: 'one' })
})

it.each(['/d/hub/s/one', '/inbox?from=notification', '/d/hub/s/%E0%A4%A?from=notification', '/d/hub/s/one?from=notifications'])(
  'nothing else is a start by one, nor changed: %s',
  (address) => {
    history.replaceState(null, '', address)
    readNotificationStart('/')
    expect(location.pathname + location.search).toBe(address)
    expect(notificationStart()).toBeNull()
  },
)
