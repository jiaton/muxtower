import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { ConversationView } from './conversation-view'

// Thoughts between the calls of one run, in the run's line and in the run once it is open.
const call = (seq: number, text: string): ConversationItem => ({ seq, kind: 'tool', tool_name: 'Read', text, status: 'done' })
const thought = (seq: number, text: string): ConversationItem => ({ seq, kind: 'thinking', text, status: 'done', thought: `t${seq}` })
const run = [call(1, '/a.ts'), thought(2, 'Now the other one'), call(3, '/b.ts'), thought(4, 'Both name the old table')]
const view = (items: ConversationItem[], working = false) => <ConversationView items={items} working={working} />
const show = (items: ConversationItem[], working = false) => render(view(items, working), { wrapper: wrapper() })
const line = () => screen.getByRole('button', { name: /^Read 2 files/ })

it("counts a run's thoughts in its line, and lists them among its calls in their order once it is open", () => {
  show([...run, call(5, '/c.ts'), { seq: 6, kind: 'reply', text: 'Done.' }])
  const button = screen.getByRole('button', { name: 'Read 3 files · 2 thoughts' })
  expect(screen.queryByText(/Now the other one/)).toBeNull()
  fireEvent.click(button)
  const listed = within(screen.getByRole('list')).getAllByRole('listitem')
  expect(listed.map((li) => /a\.ts|b\.ts|c\.ts|Now the other|Both name/.exec(li.textContent ?? '')?.[0])).toEqual([
    'a.ts',
    'Now the other',
    'b.ts',
    'Both name',
    'c.ts',
  ])
})

it('shows the latest thought of a run under its line only while the agent is at it', () => {
  const { rerender } = show(run, true)
  expect(line()).toHaveTextContent('Read 2 files · 2 thoughts')
  expect(line()).toHaveTextContent('Both name the old table')
  expect(screen.queryByText(/Now the other one/)).toBeNull()
  rerender(view([...run.slice(0, 3), thought(4, 'Both name the old table, one in a comment')], true)) // as it is written
  expect(line()).toHaveTextContent('one in a comment')
  fireEvent.click(line()) // open, it stands in the list and not twice
  expect(screen.getAllByText(/one in a comment/)).toHaveLength(1)
  fireEvent.click(line())
  rerender(view(run, false))
  expect(line()).not.toHaveTextContent('Both name')
  rerender(view([...run, { seq: 5, kind: 'reply', text: 'Next, the page.' }], true)) // the agent went on past the run
  expect(line()).toHaveAccessibleName('Read 2 files · 1 thought')
  expect(screen.getByRole('button', { name: 'Thought · Both name the old table' })).toBeInTheDocument()
})

it('counts the calls and thoughts of a run as it grows, and keeps the thought being written in view', () => {
  const written = (seq: number, text: string): ConversationItem => ({ ...thought(seq, text), status: 'running' })
  const said = (items: ConversationItem[]) => {
    rerender(view(items, true))
    return screen.getAllByRole('button').map((button) => button.textContent)
  }
  const { rerender } = show(run.slice(0, 1), true)
  expect(said(run.slice(0, 1))).toEqual(['Read a.ts'])
  expect(said([run[0]!, written(2, 'Now')])).toEqual(['Read a.ts · 1 thoughtNow'])
  expect(said([run[0]!, written(2, 'Now the other')])).toEqual(['Read a.ts · 1 thoughtNow the other'])
  expect(said(run.slice(0, 3))).toEqual(['Read 2 files · 1 thoughtNow the other one']) // the next call: nothing jumps out
  expect(said([...run.slice(0, 3), written(4, 'Both')])).toEqual(['Read 2 files · 2 thoughtsBoth'])
  expect(said([...run, call(5, '/c.ts')])).toEqual(['Read 3 files · 2 thoughtsBoth name the old table'])
})

it('keeps a thought opened in a run open when the run is closed and opened again', () => {
  show(run)
  fireEvent.click(line())
  const inside = () => within(screen.getByRole('list')).getByRole('button', { name: 'Thought · Now the other one' })
  fireEvent.click(inside())
  fireEvent.click(line())
  fireEvent.click(line())
  expect(inside()).toHaveAttribute('aria-expanded', 'true')
})
