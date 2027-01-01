import { expect, it } from 'vitest'
import { KEYS_END_SINCE, removalWords } from './removal'

const base =
  "Its sessions leave the lists, and it can only join again with a new code. This hub's devices lose their direct access to it. " +
  'A device paired with the computer itself keeps its access: end it there, in its own paired devices.'
const offline = 'It is offline: direct access ends when it next connects.'
const older = 'It runs an older muxtower: direct access ends only once it is updated.'
const both = 'It runs an older muxtower and it is offline: direct access ends only once it is updated.'

it.each([
  ['online', true, KEYS_END_SINCE, null],
  ['online, later still', true, '99.0', null],
  ['offline', false, KEYS_END_SINCE, offline],
  ['older', true, '0.1.99', older],
  ['not known', true, null, older],
  ['no release', true, 'dev', older],
  ['offline and older', false, '0.1.99', both],
  ['offline, not known', false, undefined, both],
])('what ends, and when: %s', (_, online, version, when) => {
  expect(removalWords({ online, version })).toEqual({ what: base, when })
})
