import { beforeEach, expect, it } from 'vitest'
import { useLookedAt } from './looked-at-store'

const { look } = useLookedAt.getState()
const kept = () => Object.keys(useLookedAt.getState().chips)
beforeEach(() => useLookedAt.setState({ chips: {} }))

it('keeps the group each session was last looked at in, the newest 300', () => {
  for (let i = 1; i <= 300; i++) look(`home/s${i}`, 'one')
  look('home/s1', 'two') // seen again: no longer the oldest
  look('home/s301', 'one')
  expect(kept()).toHaveLength(300)
  expect(useLookedAt.getState().chips).toMatchObject({ 'home/s1': 'two', 'home/s301': 'one' })
  expect(kept()).not.toContain('home/s2')
  expect(kept().slice(-2)).toEqual(['home/s1', 'home/s301'])
})

it('is written once for the same session in the same group', () => {
  look('home/a', 'one')
  const before = useLookedAt.getState()
  look('home/a', 'one')
  expect(useLookedAt.getState()).toBe(before)
})

it('hears what another window kept', () => {
  look('home/a', 'one')
  const key = 'muxtower.looked-at'
  const stored = JSON.parse(localStorage.getItem(key)!) as { state: object }
  localStorage.setItem(key, JSON.stringify({ ...stored, state: { chips: { 'home/b': 'two' } } }))
  window.dispatchEvent(new StorageEvent('storage', { key }))
  look('home/c', 'one')
  expect(useLookedAt.getState().chips).toEqual({ 'home/b': 'two', 'home/c': 'one' })
})
