import { fireEvent, render, screen } from '@testing-library/react'
import { useRef } from 'react'
import { beforeEach, expect, it } from 'vitest'
import { useListMemory } from '../store'
import { useScrollMemory } from './use-scroll-memory'

function List({ of = 'all', active = true, ready = true }: { of?: string; active?: boolean; ready?: boolean }) {
  const ref = useRef<HTMLDivElement>(null)
  useScrollMemory(ref, of, active, ready)
  return <div ref={ref} data-testid="list" />
}
const list = () => screen.getByTestId('list')
const scrollTo = (top: number) => {
  list().scrollTop = top
  fireEvent.scroll(list())
}
/** Rows drawn above what the reader sees: the browser moves the place with them, and tells of it only later. */
const rowsAbove = (px: number) => (list().scrollTop += px)

beforeEach(() => useListMemory.setState({ positions: { all: 300, web: 40 } }))

it('puts the list back where it was once its sessions are there, for each query, and when it shows again', () => {
  const { rerender } = render(<List ready={false} />)
  expect(list().scrollTop).toBe(0)
  rerender(<List />)
  expect(list().scrollTop).toBe(300)
  rerender(<List of="web" />)
  expect(list().scrollTop).toBe(40)
  rerender(<List of="web" active={false} />)
  list().scrollTop = 0 // hidden, a box has no place
  rerender(<List of="web" />)
  expect(list().scrollTop).toBe(40)
})

it('leaves it there when more sessions are waited for later: a computer reached directly while its hub is away', () => {
  const { rerender } = render(<List />)
  scrollTo(500)
  rerender(<List ready={false} />)
  rowsAbove(80)
  rerender(<List />)
  expect(list().scrollTop).toBe(580)
})

it('leaves it where the reader scrolled before all the sessions were there', () => {
  const { rerender } = render(<List ready={false} />)
  scrollTo(500)
  rowsAbove(80)
  rerender(<List />)
  expect(list().scrollTop).toBe(580)
})
