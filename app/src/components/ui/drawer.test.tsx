import { act, render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { Drawer, DrawerContent } from './drawer'

// A list as `_sessions` holds it: on a page of its own, beside the open page, or in a drawer over that.
type At = { drawer: boolean; open?: boolean; beside?: boolean; wide?: boolean }
const list = ({ drawer, open = false, beside, wide }: At) => (
  <Drawer drawer={drawer} open={open} onOpenChange={() => {}} label="Sessions" beside={beside} wide={wide}>
    <DrawerContent>
      <input aria-label="Search" />
    </DrawerContent>
  </Drawer>
)
const shown = () => screen.getByLabelText('Search').style.display !== 'none'
function turned(...steps: At[]) {
  const { rerender } = render(list(steps[0]!))
  for (const step of steps.slice(1)) act(() => rerender(list(step)))
}
const BESIDE = { drawer: false, beside: true }

it('a list beside the page, folded into a shut drawer: hidden until it is wanted, as where it began in one', () => {
  turned(BESIDE, { drawer: true })
  expect(shown()).toBe(false)
})

it('it is shown as the drawer opens, and keeps what it holds', () => {
  const { rerender } = render(list(BESIDE))
  const field = screen.getByLabelText<HTMLInputElement>('Search')
  field.value = 'docs'
  act(() => rerender(list({ drawer: true })))
  act(() => rerender(list({ drawer: true, open: true })))
  expect(shown()).toBe(true)
  expect(screen.getByLabelText('Search')).toBe(field)
  expect(field.value).toBe('docs')
  act(() => rerender(list({ drawer: true })))
  expect(shown()).toBe(true) // opened once: it opens again at once
})

it('unfolded, it is there again, and hidden at each fold', () => {
  turned(BESIDE, { drawer: true }, BESIDE)
  expect(shown()).toBe(true)
  turned(BESIDE, { drawer: true }, BESIDE, { drawer: true })
  expect(screen.getAllByLabelText('Search').at(-1)!.style.display).toBe('none')
})

it.each([
  ['a phone’s list, a session opened from it: Back is that list at once', { drawer: false }, { drawer: true }],
  ['a layout picked that leaves the list out, in a window as wide as before', BESIDE, { drawer: true, wide: true }],
  ['folded with the drawer open', BESIDE, { drawer: true, open: true }],
] as [string, At, At][])('it stays shown: %s', (_, before, after) => {
  turned(before, after)
  expect(shown()).toBe(true)
})
