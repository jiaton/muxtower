import { render, screen } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { MissingFolder } from './missing-folder'

const was = Element.prototype.scrollIntoView
afterEach(() => {
  Element.prototype.scrollIntoView = was
})

it('comes into view whole, also where scrolling returns a promise, and goes again', () => {
  const scrolled = vi.fn(() => Promise.resolve())
  Element.prototype.scrollIntoView = scrolled as unknown as typeof was
  const { unmount } = render(
    <StrictMode>
      <MissingFolder path="/home/me/new" onCreate={() => {}} onCancel={() => {}} />
    </StrictMode>,
  )
  expect(scrolled).toHaveBeenCalledWith({ block: 'nearest' })
  expect(screen.getByRole('button', { name: 'Create and start' })).toBeInTheDocument()
  expect(unmount).not.toThrow()
})
