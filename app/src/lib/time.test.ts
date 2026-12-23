import { expect, it } from 'vitest'
import { waitWords } from './time'

it('a wait in the unit it is read in', () => {
  expect([45, 119, 120, 121, 7140, 7200, 7201, 86_400].map(waitWords)).toEqual([
    '45 s',
    '119 s',
    '2 min',
    '3 min',
    '119 min',
    '2 h',
    '2 h 1 min',
    '24 h',
  ])
})
