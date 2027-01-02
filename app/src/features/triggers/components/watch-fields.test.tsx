import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { expect, it } from 'vitest'
import { session } from '../test/hub'
import { byEvents } from '../test/timers'
import { NOTHING_WATCHED, unseenOf, watchProblems, type Watched } from '../model/watched'
import { WatchFields } from './watch-fields'

const SESSIONS = [session('builder'), session('writer'), session('buyer', { project: 'acme/deals' })]

const WAS = byEvents('tell-me', { watched: { count: 1, first: [{ session_id: 's-old', name: 'keeper', gone: true }] } })

function open(start: Watched = NOTHING_WATCHED) {
  const now = { value: start }
  function Form() {
    const [value, set] = useState(start)
    now.value = value
    return <WatchFields value={value} set={set} errors={watchProblems(value)} sessions={SESSIONS} unseen={unseenOf(value, SESSIONS, WAS)} />
  }
  render(<Form />)
  return now
}
const options = (name: string) => [...screen.getByRole<HTMLSelectElement>('combobox', { name }).options].map((o) => o.text)
const pick = (name: string, value: string) => fireEvent.change(screen.getByRole('combobox', { name }), { target: { value } })
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

it('one session, then another: a picked one is not offered twice, and a row can go again', () => {
  const now = open()
  expect(screen.getByRole('alert')).toHaveTextContent('Choose a session.')
  expect(screen.queryByRole('button', { name: 'Another session' })).toBeNull() // the first is still to be picked
  pick('Watched session', 'builder')
  expect(screen.queryByRole('alert')).toBeNull()
  press('Another session')
  expect(options('Watched session 2')).toEqual(['Choose a session', 'buyer · deals', 'writer · shop'])
  pick('Watched session 2', 'writer')
  expect(now.value.sessions).toEqual(['builder', 'writer'])
  press('Remove watched session 1')
  expect(now.value).toEqual({ sessions: ['writer'], project: null, on: ['finished'] })
})

it('any session of a project stands alone, and one session takes its place', () => {
  const now = open()
  expect(options('Watched session')).toContain('Any session of shop')
  pick('Watched session', `any of ${SESSIONS[0]!.project}`)
  expect(now.value.project).toBe(SESSIONS[0]!.project)
  expect(screen.queryByRole('button', { name: 'Another session' })).toBeNull()
  pick('Watched session', 'writer')
  expect(now.value).toMatchObject({ project: null, sessions: ['writer'] })
})

it('what happens: several at once, and none is said', () => {
  const now = open({ ...NOTHING_WATCHED, sessions: ['builder'] })
  press('Failed')
  expect(now.value.on).toEqual(['finished', 'failed'])
  press('Finished')
  press('Failed')
  expect(screen.getByRole('alert')).toHaveTextContent('Pick what happens.')
})

it('one that is gone stays, marked by its name; it can be taken out, and is not offered again', () => {
  const now = open({ ...NOTHING_WATCHED, sessions: ['s-old', 'writer', 'builder'] })
  const chosen = () => screen.getAllByRole<HTMLSelectElement>('combobox').map((c) => c.selectedOptions[0]!.text)
  expect(chosen()).toEqual(['keeper · gone', 'writer · shop', 'builder · shop'])
  expect(options('Watched session 2')).not.toContain('keeper · gone')
  press('Another session') // one is there still, though as many are named as there are
  press('Remove watched session 4')
  press('Remove watched session 1')
  expect(now.value.sessions).toEqual(['writer', 'builder'])
  expect(options('Watched session')).not.toContain('keeper · gone')
})

it('one that is gone and nobody can name', () => {
  open({ ...NOTHING_WATCHED, sessions: ['s-older'] })
  expect(options('Watched session')[0]).toBe('A session · gone')
})
