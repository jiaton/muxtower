import { expect, it } from 'vitest'
import { wallClock } from './zone'

it.each([
  ['0002-01-05', '0002-01-05T12:00:00Z'],
  ['0202-01-05', '0202-01-05T12:00:00Z'],
  ['2027-01-05', '2027-01-05T12:00:00Z'],
  ['+010000-01-01', '+010000-01-01T12:00:00Z'],
])('a day is one that can be read again, in any year: %s', (day, at) => {
  expect(wallClock(Date.parse(at), 'UTC')).toEqual({ day, time: '12:00' })
  expect(new Date(`${day}T12:00:00Z`).getTime()).toBe(Date.parse(at))
})
