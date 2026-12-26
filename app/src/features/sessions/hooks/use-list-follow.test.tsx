import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionList } from '../components/session-list'
import { followTab, useListFollow } from '../follow-store'
import type { SessionEntry } from '../model/facets'
import type { Held } from '../model/list'
import type { Group } from '../model/query'
import { useListPrefs } from '../store'

vi.mock('../components/session-list-row', () => ({
  SessionListRow: ({ entry, children }: { entry: SessionEntry; children?: ReactNode }) => (
    <>
      <a href={`#${entry.key}`} data-row-link>
        {entry.session.name}
      </a>
      {children}
    </>
  ),
}))
vi.mock('../components/side-chats', () => ({
  SideChats: ({ entries }: { entries: SessionEntry[] }) =>
    entries.map((e) => (
      <a key={e.key} href={`#${e.key}`} data-side-chat={e.key}>
        {e.session.name}
      </a>
    )),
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
  useListFollow.setState({ key: null, pending: false, aside: null })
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
function List({ groups, open, guest, held }: { groups: Group[]; open: string; guest?: boolean; held?: Held }) {
  const chosen = useListFollow((s) => s.key === `d1/${open}`)
  return (
    <div data-box style={{ overflowY: 'auto' }}>
      <SessionList groups={groups} held={held} selectedKey={`d1/${open}`} follow={{ chosen, guest }} />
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
  followTab('d1/late', {}, true)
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
    followTab('d1/late', {}, true)
  })
  expect(scrolled()).toBe(TOP)
  expect(brought).toEqual([]) // it is there already
})

it('starts fresh with the open session’s own tab clicked again, the session still not listed', () => {
  const { rerender } = chosenEarly()
  wheel()
  followTab('d1/late', {}, true)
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

describe('a row clicked while the chosen tab’s session is the open one', () => {
  const ROW = 100
  const folder = (label: string, ids: string[]): Group => ({ ...project(label, ids), key: `folder:${label}`, kind: 'folder' })
  /** Each row as high as the next, no browser that keeps the view's place by itself. */
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      const at = [...document.querySelectorAll('[data-row], [data-side-chat]')].indexOf(this)
      const top = at < 0 ? 0 : at * ROW - scrolled()
      return { top, bottom: top + ROW } as DOMRect
    })
  })
  const click = (guest: boolean, on = 'four', held?: Held) => {
    followTab('d1/guest', {}, true)
    const all = [folder('notes', ['guest']), folder('sheets', ['three', 'four'])]
    const { rerender } = render(<List groups={all} open="guest" guest={guest} held={held} />, { wrapper: wrapper() })
    document.querySelector('[data-box]')!.scrollTop = 150
    brought = []
    fireEvent.pointerDown(screen.getByText(on))
    fireEvent.click(screen.getByText(on))
    return (groups: Group[]) => rerender(<List groups={groups} open={on} held={held} />)
  }

  it('stays under the pointer when the chosen session leaves the group above it', () => {
    click(true)([folder('sheets', ['three', 'four'])])
    expect(scrolled()).toBe(150 - ROW)
    expect(brought).toEqual([])
  })

  it('stays under the pointer as a side chat too', () => {
    const held = { sideChats: new Map([['d1/four', [entry('chat')]]]) }
    click(true, 'chat', held)([folder('sheets', ['three', 'four'])])
    expect(scrolled()).toBe(150 - ROW)
    expect(brought).toEqual([])
  })

  it('stays where the reader scrolled it to before its session is open', () => {
    const open = click(true)
    const box = document.querySelector('[data-box]')!
    box.scrollTop = 180
    fireEvent.scroll(box)
    open([folder('sheets', ['three', 'four'])])
    expect(scrolled()).toBe(180 - ROW)
  })

  it('stays under the pointer when the chosen session goes back to a group further up', () => {
    click(true)([folder('first', ['guest', 'new']), folder('sheets', ['three', 'four'])])
    expect(scrolled()).toBe(150 + ROW)
    expect(brought).toEqual([])
  })

  it('comes into view as ever when the chosen session is at home in its group', () => {
    click(false)([folder('notes', ['guest']), folder('sheets', ['three', 'four'])])
    expect(scrolled()).toBe(150)
    expect(brought).toEqual(['d1/four'])
  })
})

describe('the chosen tab’s own row or side chat', () => {
  const held = { sideChats: new Map([['d1/other', [entry('chat')]]]) }
  const press = (id: string, open: string, how = {}) => {
    followTab(`d1/${id}`, { q: 'soup' }, true)
    render(<List groups={AFTER} open={open} held={held} />, { wrapper: wrapper() })
    fireEvent.click(screen.getByText(id), how)
    return useListFollow.getState()
  }

  it.each(['late', 'chat'])('ends the choice when it is what opens the session (%s); the way back stays', (id) => {
    expect(press(id, 'one')).toMatchObject({ key: null, pending: false, aside: { q: 'soup' } })
  })

  it.each(['late', 'chat'])('keeps the choice while it is the open one (%s)', (id) => {
    expect(press(id, id).key).toBe(`d1/${id}`)
  })

  it.each([{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }])('keeps the choice when it opens elsewhere (%o)', (how) => {
    expect(press('late', 'one', how).key).toBe('d1/late')
  })
})

it('listens to the list’s scrolling after a click on a row only while the list is there', () => {
  followTab('d1/late', {}, true)
  const { unmount } = render(<List groups={AFTER} open="late" guest />, { wrapper: wrapper() })
  const box = document.querySelector('[data-box]')!
  const heard = [vi.spyOn(box, 'addEventListener'), vi.spyOn(box, 'removeEventListener')]
  const scrolls = () => heard.map((spy) => spy.mock.calls.filter(([type]) => type === 'scroll').map(([, listener]) => listener))
  fireEvent.click(screen.getByText('other'))
  expect(scrolls()).toEqual([[expect.any(Function)], []])
  unmount()
  const [added, removed] = scrolls()
  expect(removed).toContain(added![0]) // beside what others in the list listened with
})
