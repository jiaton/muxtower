import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Button } from './button'
import { Popover } from './popover'

const real = window.matchMedia
afterEach(() => {
  window.matchMedia = real
})

it.each([
  ['a popover', false],
  ['a phone sheet', true],
])('as %s, has a button on its title line', async (_, sheet) => {
  window.matchMedia = ((query: string) => ({
    matches: sheet, media: query, addEventListener: () => {}, removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia // prettier-ignore
  const add = vi.fn()
  render(
    <Popover title="Triggers" trigger={<Button>Open</Button>} actions={<Button onClick={add}>New</Button>}>
      <p>Body</p>
    </Popover>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Open' }))
  const panel = await screen.findByRole('dialog', { name: 'Triggers' })
  const button = within(panel).getByRole('button', { name: 'New' })
  const title = within(panel).getByRole('heading', { name: 'Triggers' })
  expect(title.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(button.compareDocumentPosition(screen.getByText('Body')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  fireEvent.click(button)
  expect(add).toHaveBeenCalledOnce()
})
