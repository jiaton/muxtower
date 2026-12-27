import { expect, it } from 'vitest'
import { projectOf } from '@/features/sessions/model/facets'
import { keepPin, pinsKnob } from './pins-knob'
import { scenes } from './scenes'

const pinned = (search: string) =>
  scenes()
    .map(({ session }) => ({ ...session, ...pinsKnob(new URLSearchParams(search), session.id) }))
    .filter((s) => s.pinned)

it('pins nothing without the knob; with it seven sessions of five projects, two of one name', () => {
  expect(pinned('')).toEqual([])
  const seven = pinned('?pins')
  expect(seven).toHaveLength(7)
  expect(new Set(seven.map(projectOf)).size).toBe(5)
  expect(new Set(seven.map((s) => s.name)).size).toBe(6)
})

it('starts with the pins as this browser left them, over the knob’s', () => {
  keepPin('pm', false)
  keepPin('docs', true)
  expect(pinned('').map((s) => s.id)).toEqual(['docs'])
  expect(pinned('?pins').map((s) => s.id)).toContain('docs')
  expect(pinned('?pins').map((s) => s.id)).not.toContain('pm')
})
