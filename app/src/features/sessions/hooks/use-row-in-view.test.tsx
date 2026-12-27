import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { wrapper } from '@/test/render'
import { SessionList } from '../components/session-list'
import type { SessionEntry } from '../model/facets'
import type { Group } from '../model/query'

vi.mock('../components/session-list-row', () => ({
  SessionListRow: ({ entry }: { entry: SessionEntry }) => (
    <a href={`#${entry.key}`} data-row-link>
      {entry.session.name}
    </a>
  ),
}))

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
})

const daemon = { id: 'd1', name: 'hub', url: 'http://hub.test', token: 't' } as Daemon
const entry = (id: string) => ({ key: `d1/${id}`, daemon, session: { id, name: id, state: 'idle' } as Session }) as SessionEntry

/** The list in the box that scrolls it (its scrollbar is the box's own), and something else on the page. */
function Page({ rows, open, settling }: { rows: string[]; open?: string; settling?: boolean }) {
  const groups: Group[] = [{ key: 'garden', label: 'garden', implies: {}, entries: rows.map(entry) }]
  return (
    <>
      <button>beside</button>
      <div data-testid="box" style={{ overflowY: 'auto' }}>
        <button>over the list</button>
        <SessionList groups={groups} selectedKey={open && `d1/${open}`} settling={settling} />
      </div>
    </>
  )
}
const BEFORE = ['one', 'two']
const AFTER = [...BEFORE, 'late']
const box = () => screen.getByTestId('box')
const one = () => screen.getByText('one')
const beside = () => screen.getByText('beside')

/** A session is open that the list does not have yet; `meanwhile` happens; then it is listed. */
function listedLate({ before, meanwhile }: { before?: () => void; meanwhile?: () => void }) {
  const { rerender } = render(<Page rows={BEFORE} />, { wrapper: wrapper() })
  before?.()
  rerender(<Page rows={BEFORE} open="late" />)
  meanwhile?.()
  rerender(<Page rows={AFTER} open="late" />)
  rerender(<Page rows={AFTER} open="late" />) // drawn again
  return (open: string) => rerender(<Page rows={AFTER} open={open} />)
}

it('brings a session listed late into view, once, the list untouched', () => {
  listedLate({})
  expect(brought).toEqual(['d1/late'])
})

it.each([
  ['the wheel', () => fireEvent.wheel(one())],
  ['a finger', () => fireEvent.touchMove(one())],
  ['the pointer', () => fireEvent.pointerDown(one())],
  ['a key', () => fireEvent.keyDown(one(), { key: 'ArrowDown' })],
  ['its scrollbar', () => fireEvent.pointerDown(box())],
  ['the wheel, beside its rows', () => fireEvent.wheel(box())],
])('does not move once the list was used with %s, however late the session is listed', (_, use) => {
  const open = listedLate({ meanwhile: use })
  expect(brought).toEqual([])
  open('one') // the next one opened comes into view as ever
  expect(brought).toEqual(['d1/one'])
})

it('does not move after a key that scrolls the list from outside: it was the last thing pressed', () => {
  listedLate({ before: () => fireEvent.pointerDown(box()), meanwhile: () => fireEvent.keyDown(document.body, { key: 'PageDown' }) })
  expect(brought).toEqual([])
})

it('does not move when its scrollbar, held since before the session opened, is dragged on', () => {
  listedLate({ before: () => fireEvent.pointerDown(box()), meanwhile: () => fireEvent.scroll(box()) })
  expect(brought).toEqual([])
})

const letGo = () => {
  fireEvent.pointerDown(box())
  fireEvent.pointerUp(box())
}
const letGoUnheard = () => {
  fireEvent.pointerDown(box())
  fireEvent.pointerMove(beside(), { buttons: 0 })
}
it.each([
  ['a scroll with nothing held: a place put back, the app’s own, a changed layout', undefined, () => fireEvent.scroll(box())],
  ['a scroll after its scrollbar was let go', letGo, () => fireEvent.scroll(box())],
  ['a scroll after its scrollbar was let go where the page did not hear it', letGoUnheard, () => fireEvent.scroll(box())],
  ['a press beside it', undefined, () => fireEvent.pointerDown(beside())],
  ['a key after a press beside it', () => fireEvent.pointerDown(beside()), () => fireEvent.keyDown(document.body, { key: 'PageDown' })],
  ['a key sent to the window itself', letGo, () => fireEvent.keyDown(window, { key: 'PageDown' })],
  ['a key that scrolls nothing', letGo, () => fireEvent.keyDown(document.body, { key: 'k' })],
])('takes for no use of the list: %s', (_, before, meanwhile) => {
  listedLate({ before, meanwhile })
  expect(brought).toEqual(['d1/late'])
})

/** The open session's row is there, and the list is laid out anew twice: still settling, then known. */
function laidOutAnew(meanwhile?: () => void) {
  const { rerender } = render(<Page rows={BEFORE} open="two" settling />, { wrapper: wrapper() })
  expect(brought).toEqual(['d1/two'])
  expect(box().style.overflowAnchor).toBe('none')
  meanwhile?.()
  rerender(<Page rows={['two', 'one']} open="two" settling />)
  rerender(<Page rows={['one', 'two']} open="two" />)
  rerender(<Page rows={['two', 'one']} open="two" />) // known since: a later change moves nothing
  expect(box().style.overflowAnchor).toBe('')
}

it('keeps the open session in view while the list settles, and no longer', () => {
  laidOutAnew()
  expect(brought).toEqual(['d1/two', 'd1/two', 'd1/two'])
})

it('leaves a list that settles where the reader took it', () => {
  laidOutAnew(() => {
    fireEvent.wheel(one())
    expect(box().style.overflowAnchor).toBe('') // the browser holds what they read
  })
  expect(brought).toEqual(['d1/two'])
})

it('gives the browser its anchoring back when the open session has left a list that settled', () => {
  const { rerender } = render(<Page rows={BEFORE} open="two" settling />, { wrapper: wrapper() })
  rerender(<Page rows={['one']} open="two" />)
  expect(box().style.overflowAnchor).toBe('')
})

it.each(['one', 'over the list'])('leaves a list that settles where the keyboard’s focus went into it: %s', (at) => {
  laidOutAnew(() => {
    fireEvent.keyDown(beside(), { key: 'Tab' })
    act(() => screen.getByText(at).focus())
    expect(box().style.overflowAnchor).toBe('')
  })
  expect(brought).toEqual(['d1/two'])
})

it('brings another session opened while the list settles once, as ever', () => {
  const { rerender } = render(<Page rows={AFTER} open="two" settling />, { wrapper: wrapper() })
  rerender(<Page rows={AFTER} open="one" settling />)
  expect(brought).toEqual(['d1/two', 'd1/one'])
  expect(box().style.overflowAnchor).toBe('')
  rerender(<Page rows={['late', 'two', 'one']} open="one" settling />)
  rerender(<Page rows={AFTER} open="one" />)
  expect(brought).toEqual(['d1/two', 'd1/one'])
})
