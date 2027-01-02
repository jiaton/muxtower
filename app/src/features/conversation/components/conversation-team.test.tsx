import { readFileSync } from 'node:fs'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { threads } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { runOf } from '../model/team'
import { useTeamOpen } from '../team-open'
import { ConversationView } from './conversation-view'

const at = '2026-11-16T10:00:00Z'
const task = (seq: number, name: string, words: string): ConversationItem => {
  const head = `[muxtower task from ${name} (reviews) · s-${name}] `
  return { seq, kind: 'prompt', text: head + words, at, team: { via: 'task', name, role: 'reviews', session_id: `s-${name}`, body_at: head.length, kind: 'teammate' } }
} // prettier-ignore
const items: ConversationItem[] = [
  { seq: 1, kind: 'prompt', text: 'Plan the launch', at },
  { seq: 2, kind: 'reply', text: 'Planned.', at },
  task(3, 'docs', 'Review the draft'),
  { seq: 4, kind: 'tool', tool_name: 'Bash', text: 'make check', status: 'done', at },
  { seq: 5, kind: 'reply', text: 'Checking the links first.', at },
  { seq: 6, kind: 'reply', text: 'Reviewed: two fixes, sent back.', at },
]
const source = { daemonId: 'd1', sessionId: 's1' }

beforeEach(() => {
  useTeamOpen.setState({ open: [] })
  threads.clear()
  Element.prototype.scrollTo = vi.fn()
})

it('folds team traffic by default and keeps the last reply in full', () => {
  render(<ConversationView items={items} />)
  const header = screen.getByRole('button', { name: /1 message · docs/ })
  expect(header).toHaveAttribute('aria-expanded', 'false')
  expect(header.textContent).toContain('“Review the draft”')
  expect(screen.getByText('Reviewed: two fixes, sent back.')).toBeInTheDocument()
  expect(screen.queryByText('Checking the links first.')).toBeNull()
  expect(screen.getByText('Plan the launch')).toBeInTheDocument()
})

const runMessage = (seq: number, number: number, line = `Run ${number}, planned 14:10. Your own timer, every 10 min.`): ConversationItem => {
  const head = '[trigger check-ci] '
  return { seq, kind: 'prompt', text: `${head}${line}\nLook at CI.`, at, team: { via: 'task', name: 'check-ci', role: null, session_id: null, body_at: head.length, kind: 'trigger' } }
} // prettier-ignore

it("a timer's run by its name and number, and how it ended; no second line without the hub's word", () => {
  const run = [runMessage(1, 7), { seq: 2, kind: 'reply', text: 'Green.', at } as ConversationItem]
  const { rerender } = render(<ConversationView items={run} />)
  expect(screen.getByRole('button', { name: 'check-ci · run 7' }).textContent).toBe('check-ci · run 7')
  rerender(<ConversationView items={run} results={new Map([['check-ci 7', { result: 'nothing_new' }]])} />)
  expect(screen.getByRole('button', { name: /run 7/ }).textContent).toBe('check-ci · run 7nothing new')
  fireEvent.click(screen.getByRole('button', { name: /run 7/ }))
  expect(document.querySelector('[data-team-prompt]')!.textContent).toMatch(/^check-ci · run 7 →nothing newRun 7, planned 14:10/)
})

const LINES = JSON.parse(readFileSync('../daemon/tests/trigger_runs.json', 'utf8')) as Record<
  'runs' | 'others',
  { line: string; number: number | null }[]
>

it.each([...LINES.runs, ...LINES.others])('the hub’s first line "$line" is run $number', ({ line, number }) => {
  expect(runOf(runMessage(1, 0, line))).toEqual(number === null ? null : { name: 'check-ci', number })
})

it('a run asked for with Run now stands among the planned ones', () => {
  const [planned, asked] = LINES.runs
  render(<ConversationView items={[runMessage(1, 7, planned!.line), runMessage(2, 8, asked!.line)]} />)
  expect(screen.getByRole('button', { name: /check-ci/ }).textContent).toBe('check-ci · runs 7–8')
})

it('several runs of one timer in a row are one line', () => {
  const runs = [5, 6, 7].map((n) => runMessage(n, n))
  render(<ConversationView items={runs} results={new Map([['check-ci 5', { result: 'nothing_new' }], ['check-ci 6', { result: 'nothing_new' }], ['check-ci 7', { result: 'failed' }]])} />) // prettier-ignore
  expect(screen.getByRole('button', { name: /check-ci/ }).textContent).toBe('check-ci · runs 5–7nothing new ×2, failed')
})

const TOLD = 'Run 4, set off just now. Your own, when one of 3 sessions finishes.\nGive each the next piece.\n\nbuilder finished: "The cart total is right."\nwriter finished: "The notes are in."\nkeeper finished: "Reviewed."' // prettier-ignore
const three = { count: 3, what: 'finished' as const, first: [{ session_id: 's-builder', name: 'builder' }] }

it('a run that tells of three sessions: so many and its name once, and a line for each as the message has it', () => {
  const head = '[trigger next-piece] '
  const item = { ...runMessage(1, 4), text: head + TOLD, team: { ...runMessage(1, 4).team!, name: 'next-piece', body_at: head.length } }
  const view = (result: 'finished' | 'failed' | null) => (
    <ConversationView items={[item]} results={new Map([['next-piece 4', { result, told: three }]])} />
  )
  const { rerender } = render(view('finished'))
  const row = () => screen.getByRole('button', { name: /^next-piece/ })
  expect(row().textContent).toBe('next-piece · run 43 sessions finished')
  fireEvent.click(row())
  const shown = document.querySelector('[data-team-prompt]')!
  expect(shown.textContent).toBe(TOLD) // neither its name nor "3 sessions finished" again
  expect(shown.querySelector('.whitespace-pre-wrap')).toHaveTextContent('keeper finished')
  rerender(view('failed'))
  expect(row().textContent).toBe('next-piece · run 43 sessions finished · failed')
  rerender(view(null)) // not ended yet
  expect(row().textContent).toBe('next-piece · run 43 sessions finished')
})

it('of several such runs in one group each says whose doing it tells of', () => {
  const results = new Map([['check-ci 4', { result: 'finished' as const, told: three }], ['check-ci 5', { result: 'nothing_new' as const, told: { ...three, count: 1 } }]]) // prettier-ignore
  render(<ConversationView items={[runMessage(1, 4), runMessage(2, 5)]} results={results} />)
  const row = screen.getByRole('button', { name: /^check-ci/ })
  expect(row.textContent).toBe('check-ci · runs 4–5finished, nothing new')
  fireEvent.click(row)
  const said = [...document.querySelectorAll('[data-team-prompt]')].map((e) => e.textContent)
  expect(said[0]).toMatch(/^check-ci · run 4 →3 sessions finishedRun 4,/)
  expect(said[1]).toMatch(/^check-ci · run 5 →builder finished · nothing newRun 5,/)
})

it('opens in order, the teammate named, and closes again from the same row; kept per session', () => {
  const { unmount } = render(<ConversationView items={items} />)
  fireEvent.click(screen.getByRole('button', { name: /^1 message/ }))
  const inside = [...document.querySelectorAll('[data-in-group]')].map((e) => e.textContent)
  expect(inside[0]).toMatch(/^docs →Review the draft/)
  expect(inside.slice(1).join('|')).toMatch(/make check|Ran make check/)
  expect(inside.at(-1)).toContain('Checking the links first.')
  // The run's last reply stays outside the opened group.
  expect(screen.getByText('Reviewed: two fixes, sent back.').closest('[data-in-group]')).toBeNull()
  unmount()
  render(<ConversationView items={items} />) // opened again: as left
  expect(screen.getByRole('button', { name: /^1 message/ })).toHaveAttribute('aria-expanded', 'true')
  fireEvent.click(screen.getByRole('button', { name: /^1 message/ }))
  expect(document.querySelector('[data-in-group]')).toBeNull()
})

it('says a run at the end is in progress while the agent works', () => {
  const working = items.slice(0, 4)
  const { rerender } = render(<ConversationView items={working} working />)
  expect(screen.getByRole('button', { name: /message ·/ }).textContent).toContain('in progress')
  rerender(<ConversationView items={working} working={false} />)
  expect(screen.getByRole('button', { name: /message ·/ }).textContent).not.toContain('in progress')
})

it('a search into a closed group opens it at once, lands on the item, and the reader can close it', () => {
  const scrolled = vi.fn()
  Element.prototype.scrollTo = scrolled
  render(<ConversationView items={items} focus={5} source={source} />, { wrapper: wrapper() })
  const found = document.querySelector('[data-seq="5"]')!
  expect(found).not.toBeNull()
  expect(found.closest('[data-in-group]')).not.toBeNull()
  expect(found.innerHTML).toMatch(/ring-accent/)
  expect(useTeamOpen.getState().open).toEqual(['d1/s1/g3'])
  act(() => void fireEvent.click(screen.getByRole('button', { name: /^1 message/ })))
  expect(document.querySelector('[data-seq="5"]')).toBeNull()
})

it("is kept by the agent's conversation: after a /clear, a group at the same seq starts closed", () => {
  threads.set('d1/s1', 'first')
  const { unmount } = render(<ConversationView items={items} source={source} />, { wrapper: wrapper() })
  fireEvent.click(screen.getByRole('button', { name: /^1 message/ }))
  expect(useTeamOpen.getState().open).toEqual(['d1/s1/first/g3'])
  unmount()
  threads.set('d1/s1', 'second') // /clear: a new transcript, its seqs from 1 again
  const again = items.map((i) => ({ ...i }))
  const view = render(<ConversationView items={again} source={source} />, { wrapper: wrapper() })
  expect(screen.getByRole('button', { name: /^1 message/ })).toHaveAttribute('aria-expanded', 'false')
  view.unmount()
  threads.delete('d1/s1') // a source without threads: no thread in the key
  render(<ConversationView items={items} source={source} focus={5} />, { wrapper: wrapper() })
  expect(useTeamOpen.getState().open).toContain('d1/s1/g3')
})

it('closes only the chosen group from its last row and moves keyboard focus to the header', () => {
  const both = [...items, { seq: 7, kind: 'prompt' as const, text: 'Next' }, task(8, 'build', 'Check the package')]
  render(<ConversationView items={both} focus={5} />)
  fireEvent.click(screen.getByRole('button', { name: /^1 message · build/ }))
  const button = screen.getByRole('button', { name: 'Collapse 1 message · docs' })
  expect(button.closest('[data-in-group]')).toBe(screen.getByText('Checking the links first.').closest('[data-in-group]'))
  fireEvent.click(button)
  expect(screen.getByRole('button', { name: /^1 message · docs/ })).toHaveFocus()
  expect(screen.queryByText('Checking the links first.')).toBeNull()
  expect(screen.getByRole('button', { name: 'Collapse 1 message · build' })).toBeInTheDocument()
})

it('moves the single bottom control to the new last message of a growing group', () => {
  const current = items.slice(0, 4)
  const { rerender } = render(<ConversationView items={current} working />)
  fireEvent.click(screen.getByRole('button', { name: /^1 message · docs/ }))
  expect(screen.getByRole('button', { name: 'Collapse 1 message · docs' })).toBeInTheDocument()
  rerender(<ConversationView items={[...current, task(5, 'build', 'Ready for review')]} working />)
  const [button] = screen.getAllByRole('button', { name: /^Collapse / })
  expect(screen.getAllByRole('button', { name: /^Collapse / })).toHaveLength(1)
  expect(button?.closest('[data-in-group]')).toContainElement(screen.getByText('Ready for review'))
})
