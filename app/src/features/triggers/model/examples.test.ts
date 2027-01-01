import { expect, it } from 'vitest'
import { examplesFor, withExample } from './examples'
import { newForm } from './form'

const labels = (level: number) => examplesFor({ level }).map((e) => e.label)

it('only those its hub can do', () => {
  expect(examplesFor(null)).toEqual([]) // from before timers
  expect(labels(1)).toEqual(['Check the CI until it is green'])
  expect(labels(3)).toEqual(['Tell me when it is done', 'When the worker is done, wake the reviewer', ...labels(2)])
  expect(labels(2)).toEqual(['Every morning at 9 in a new session', 'Every Monday, fresh start first', 'Check the CI until it is green'])
})

it('each fills in the form', () => {
  const filled = examplesFor({ level: 2 }).map((e) => ({ ...newForm(Date.UTC(2027, 0, 6, 19, 20), 'UTC'), ...e.fills }))
  expect(filled).toMatchObject([
    { when: 'repeats', unit: 'days', time: '09:00', days: ['mon', 'tue', 'wed', 'thu', 'fri'], kind: 'start', instruction: '' },
    { when: 'repeats', unit: 'days', time: '09:00', days: ['mon'], kind: 'deliver', fresh: 'quiet', instruction: '' },
    { when: 'repeats', unit: 'minutes', every: '10', kind: 'deliver', ends: 'done', instruction: 'Look at CI. Done when it is green.' },
  ])
})

it('one picked takes the place of what was chosen for the same, and of nothing else; a text typed stays', () => {
  const [morning, , ci] = examplesFor({ level: 2 })
  const typed = { when: 'once', to: 'builder', name: 'mine', named: true } as const
  expect(withExample(typed, morning!)).toEqual({ to: 'builder', name: 'mine', named: true })
  expect(withExample({ ...typed, instruction: 'Look at the deploy.' }, ci!)).toMatchObject({ instruction: 'Look at the deploy.' })
  expect(withExample({ ...typed, instruction: '  ' }, ci!)).not.toHaveProperty('instruction')
})
