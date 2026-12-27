import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionList } from '../components/session-list'
import { followTab, useListFollow } from '../follow-store'
import type { SessionEntry } from '../model/facets'
import type { Group } from '../model/query'
import { useListPrefs } from '../store'

vi.mock('../components/session-list-row', () => ({
  SessionListRow: ({ entry }: { entry: SessionEntry }) => (
    <a href={`#${entry.key}`} data-row-link>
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
  useListFollow.setState({ to: null, aside: null })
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
  const follow = useListFollow((s) => s.to === `d1/${open}`)
  return (
    <div data-box style={{ overflowY: 'auto' }}>
      <SessionList groups={groups} selectedKey={`d1/${open}`} follow={follow} />
    </div>
  )
}
const scrolled = () => document.querySelector('[data-box]')!.scrollTop

/** A tab is chosen whose session is not listed yet: its hub is still loading, or away. */
function chosenEarly() {
  followTab('d1/late', {}, 'project')
  return render(<List groups={BEFORE} open="late" />, { wrapper: wrapper() })
}

it('goes to a chosen tab’s session that is listed late, the list untouched', () => {
  const { rerender } = chosenEarly()
  expect(scrolled()).toBe(0)
  rerender(<List groups={AFTER} open="late" />)
  expect(scrolled()).toBe(TOP)
  expect(brought).toEqual([]) // it is there already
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

/** A tab is chosen while another session is open; `meanwhile` happens before its own opens (its page still loads). */
function openedSlowly(meanwhile?: () => void) {
  const { rerender } = render(<List groups={AFTER} open="one" />, { wrapper: wrapper() })
  brought = []
  followTab('d1/late', {}, 'project')
  meanwhile?.()
  rerender(<List groups={AFTER} open="late" />)
  return (open: string) => rerender(<List groups={AFTER} open={open} />)
}
const wheel = () => fireEvent.wheel(screen.getByText('one'))

it('goes to a chosen tab’s session whose page is slow, the list untouched', () => {
  openedSlowly()
  expect(scrolled()).toBe(TOP)
  expect(brought).toEqual([]) // it is there already
})

it('stays where the owner went between the click on a tab and its session opening; the next opening is as ever', () => {
  const open = openedSlowly(wheel)
  expect(scrolled()).toBe(0)
  expect(brought).toEqual([])
  open('one')
  open('late') // Back, say
  expect(brought).toEqual(['d1/one', 'd1/late'])
})

it('starts fresh with a tab clicked again after the list was used', () => {
  openedSlowly(() => {
    wheel()
    followTab('d1/late', {}, 'project')
  })
  expect(scrolled()).toBe(TOP)
  expect(brought).toEqual([]) // it is there already
})

it('starts fresh with the open session’s own tab clicked again, the session still not listed', () => {
  const { rerender } = chosenEarly()
  wheel()
  followTab('d1/late', {}, 'project')
  rerender(<List groups={AFTER} open="late" />)
  expect(scrolled()).toBe(TOP)
  expect(brought).toEqual([]) // it is there already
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

// With its hub away a session goes by two names: the hub's, and the one its computer has it by, reached directly.
const AT_HUB = 'd1/laptop~late'
const DIRECT = 'd1~laptop/late'
const row = (key: string) => ({ ...entry('late'), key })
const listed = (key: string): Group[] => [...BEFORE, { ...project('kitchen', []), entries: [row(key)] }]

it.each([
  ['the computer’s name for it', [DIRECT]],
  ['the hub’s name for it, then the computer’s', [AT_HUB, DIRECT]],
])('stays where the owner went after a tab was chosen with its hub away, the session opened by %s', (_, names) => {
  const at = (groups: Group[], open: string) => (
    <div data-box style={{ overflowY: 'auto' }}>
      <SessionList groups={groups} selectedKey={open} />
    </div>
  )
  const { rerender } = render(at(BEFORE, 'd1/one'), { wrapper: wrapper() })
  brought = []
  followTab(AT_HUB, {}, 'project')
  wheel()
  for (const name of names) rerender(at(BEFORE, name))
  rerender(at(listed(DIRECT), DIRECT)) // a new list
  expect(brought).toEqual([])
  rerender(at(listed(DIRECT), 'd1/one'))
  rerender(at(listed(DIRECT), DIRECT)) // opened anew
  expect(brought).toEqual(['d1/one', DIRECT])
})

it.each([
  ['stays where the owner went', true, []],
  ['keeps the open session in view, the list untouched', false, [AT_HUB]],
])('its hub back, %s', (_, used, then) => {
  const at = (key: string) => (
    <div data-box style={{ overflowY: 'auto' }}>
      <SessionList groups={listed(key)} selectedKey={key} />
    </div>
  )
  const { rerender } = render(at(DIRECT), { wrapper: wrapper() })
  brought = []
  if (used) wheel()
  rerender(at(AT_HUB))
  expect(brought).toEqual(then)
})

it('starts fresh with the open session’s own tab clicked again, its hub away', () => {
  const at = (groups: Group[]) => (
    <div data-box style={{ overflowY: 'auto' }}>
      <SessionList groups={groups} selectedKey={DIRECT} />
    </div>
  )
  const { rerender } = render(at(BEFORE), { wrapper: wrapper() })
  wheel()
  followTab(AT_HUB, {}, 'project')
  rerender(at(listed(DIRECT)))
  expect(brought).toEqual([DIRECT])
})
