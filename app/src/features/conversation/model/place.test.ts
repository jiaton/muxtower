import { expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { sameItemIn } from './place'

const list = (lines: string[], step: number): ConversationItem[] =>
  lines.map((text, n) => ({ seq: (n + 1) * step, kind: text.startsWith('>') ? 'prompt' : 'reply', text }))
/** Which line (from 1) of `now` the line `at` of `old` is. */
const found = (old: string[], at: number, now: string[]) => {
  const before = list(old, 16)
  const item = sameItemIn(before, before[at - 1]!, list(now, 100))
  return item && item.seq / 100
}

it('finds an item by its kind and words, whatever its number', () => {
  expect(found(['>a', 'b', 'c'], 2, ['>a', 'b', 'c', 'd'])).toBe(2)
  expect(found(['>a', 'b', 'c'], 2, ['z', 'y', '>a', 'b', 'c'])).toBe(4)
  expect(found(['>a', 'b'], 1, ['a', '>a'])).toBe(2) // a reply with the words of a prompt is not it
})

it('counts from the end among several with the same words, and takes the nearest where there are fewer', () => {
  const said = ['>go on', 'a', '>go on', 'b', '>go on', 'c']
  expect(found(said, 3, ['>go on', 'x', ...said])).toBe(5)
  expect(found(said, 1, said.slice(2))).toBe(1)
})

it('says so when it is not there', () => {
  expect(found(['>a', 'b'], 2, ['>a', 'c'])).toBeUndefined()
})
