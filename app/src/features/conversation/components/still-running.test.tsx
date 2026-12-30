import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { StillRunning } from './still-running'

it('says what still runs in one still line, read aloud by nobody', () => {
  const { container, rerender } = render(<StillRunning tasks={['1 shell', '1 monitor']} />)
  expect(screen.getByText('Still running: 1 shell, 1 monitor')).toHaveClass('truncate')
  expect(screen.queryByRole('status')).toBeNull()
  expect(container.querySelector('[aria-live], [class*="animate"]')).toBeNull()
  rerender(<StillRunning tasks={['2 shells']} />)
  expect(screen.getByText('Still running: 2 shells')).toBeInTheDocument()
})

it('says nothing where none is known: never that nothing runs', () => {
  const { container, rerender } = render(<StillRunning tasks={[]} />)
  expect(container).toBeEmptyDOMElement()
  rerender(<StillRunning />) // a daemon older than the field
  expect(container).toBeEmptyDOMElement()
})
