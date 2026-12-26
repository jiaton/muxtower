import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionList } from '../components/session-list'
import { followTab, useListFollow } from '../follow-store'
import type { SessionEntry } from '../model/facets'
import type { Group } from '../model/query'
import { useListPrefs } from '../store'

vi.mock('../components/session-list-row', () => ({
  SessionListRow: ({ entry, line }: { entry: SessionEntry; line?: ReactNode }) => (
    <a href={`#${entry.key}`} data-row-link data-one-line={line ? '' : undefined}>
      {entry.session.name}
    </a>
  ),
}))

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const entry = (id: string) => ({ key: `d1/${id}`, daemon, session: { id, name: id, state: 'idle' } as Session }) as SessionEntry
const project = (label: string, ids: string[]): Group => ({
  key: `project:${label}`,
  label,
  kind: 'project',
  entries: ids.map(entry),
  implies: {},
})
const BEFORE = [project('garden', ['one', 'two'])]
const AFTER = [...BEFORE, project('kitchen', ['late', 'other'])]
const TOP = 500 // of the kitchen's group in the list

beforeEach(() => {
  useListPrefs.setState({ collapsed: [] })
  useListFollow.setState({ key: null, pending: false, group: null, aside: null })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
    const top = this.matches('section[aria-label="kitchen"]') ? TOP - (document.querySelector('[data-box]')?.scrollTop ?? 0) : 0
    return { top, bottom: top } as DOMRect
  })
})
let brought: string[] = []
const was = Element.prototype.scrollIntoView
beforeEach(() => {
  brought = []
  Element.prototype.scrollIntoView = function (this: Element) {
    brought.push(this.getAttribute('data-row') ?? '')
  }
})
afterEach(() => {
  Element.prototype.scrollIntoView = was
  vi.restoreAllMocks()
})

/** The list as its page draws it: `open` is the session shown, the tab chosen last is the store's. */
function List({ groups, open }: { groups: Group[]; open: string }) {
  const chosen = useListFollow((s) => s.key === `d1/${open}`)
  return (
    <div data-box style={{ overflowY: 'auto' }}>
      <SessionList groups={groups} selectedKey={`d1/${open}`} follow={{ chosen }} />
    </div>
  )
}
const scrolled = () => document.querySelector('[data-box]')!.scrollTop

/** A tab is chosen whose session is not listed yet: its hub is still loading, or away. */
function chosenEarly() {
  followTab('d1/late', {}, true)
  return render(<List groups={BEFORE} open="late" />, { wrapper: wrapper() })
}

it('goes to a chosen tab’s session that is listed late, the list untouched', () => {
  const { rerender } = chosenEarly()
  expect(scrolled()).toBe(0)
  rerender(<List groups={AFTER} open="late" />)
  expect(scrolled()).toBe(TOP)
  expect(brought).toEqual(['d1/late'])
})

it.each([
  ['the wheel', (row: HTMLElement) => fireEvent.wheel(row)],
  ['a finger', (row: HTMLElement) => fireEvent.touchMove(row)],
  ['the pointer', (row: HTMLElement) => fireEvent.pointerDown(row)],
  ['a key', (row: HTMLElement) => fireEvent.keyDown(row, { key: 'ArrowDown' })],
  ['its scrollbar', () => fireEvent.pointerDown(document.querySelector('[data-box]')!)],
])('stays where the owner went with %s before the chosen tab’s session is listed', (_, use) => {
  const { rerender } = chosenEarly()
  use(screen.getByText('one'))
  rerender(<List groups={AFTER} open="late" />)
  expect(scrolled()).toBe(0)
  expect(brought).toEqual([])
})

it('moves nothing when the chosen tab’s session is opened later by a click in the list, another one opened between', () => {
  const press = (name: string) => {
    fireEvent.pointerDown(screen.getByText(name))
    fireEvent.click(screen.getByText(name))
  }
  const { rerender } = chosenEarly()
  press('one')
  rerender(<List groups={BEFORE} open="one" />)
  rerender(<List groups={AFTER} open="one" />)
  expect(scrolled()).toBe(0)
  press('late')
  rerender(<List groups={AFTER} open="late" />)
  expect(scrolled()).toBe(0)
})

it('listens to the list’s scrolling after a click on a one-line row only while the list is there', () => {
  followTab('d1/late', {}, true)
  const { unmount } = render(<List groups={AFTER} open="late" />, { wrapper: wrapper() })
  const box = document.querySelector('[data-box]')!
  const heard = [vi.spyOn(box, 'addEventListener'), vi.spyOn(box, 'removeEventListener')]
  const scrolls = () => heard.map((spy) => spy.mock.calls.filter(([type]) => type === 'scroll').map(([, listener]) => listener))
  fireEvent.click(screen.getByText('other'))
  expect(scrolls()).toEqual([[expect.any(Function)], []])
  unmount()
  const [added, removed] = scrolls()
  expect(removed).toContain(added![0]) // beside what others in the list listened with
})
