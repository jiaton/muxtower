import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { Markdown } from './markdown'

const parses = vi.hoisted(() => ({ count: 0 }))
vi.mock('react-markdown', async (actual) => {
  const all = await actual<typeof import('react-markdown')>()
  const real = all.default
  return {
    ...all,
    default: (options: Parameters<typeof real>[0]) => {
      parses.count += 1
      return real(options)
    },
  }
})

it('parses a text once, however often it is drawn', () => {
  const { unmount } = render(<Markdown>{'**Once** only, please.'}</Markdown>)
  unmount()
  render(
    <>
      <Markdown>{'**Once** only, please.'}</Markdown>
      <Markdown>{'**Once** only, please.'}</Markdown>
    </>,
  )
  expect(screen.getAllByText('Once')).toHaveLength(2)
  expect(parses.count).toBe(1)
  render(<Markdown>{'Another *text*.'}</Markdown>)
  expect(parses.count).toBe(2)
})

it('renders aligned rows and inline math with the original delimited sources for copying', async () => {
  const inline = '\\(\\frac{a}{b}\\)'
  const aligned = '\\[\n\\begin{aligned}\nx &= 1 \\\\\ny &= 2\n\\end{aligned}\n\\]'
  const { container } = render(<Markdown>{'比例为' + inline + '。\n\n' + aligned}</Markdown>)
  await waitFor(() => expect(container.querySelectorAll('.katex')).toHaveLength(2))
  expect(container.querySelectorAll('.katex-display')).toHaveLength(1)
  expect([...container.querySelectorAll('.select-all')].map((node) => node.textContent)).toEqual([inline, aligned])
})

it('loads a picture from the web without saying where it is shown, bounded, and says its name when it cannot', () => {
  render(<Markdown>{'![Logo](https://example.com/logo.png)'}</Markdown>)
  const picture = screen.getByRole('img', { name: 'Logo' })
  expect(picture).toHaveAttribute('src', 'https://example.com/logo.png')
  expect(picture).toHaveAttribute('referrerpolicy', 'no-referrer')
  expect(picture).toHaveAttribute('loading', 'lazy')
  fireEvent.error(picture)
  expect(screen.queryByRole('img')).toBeNull()
  expect(screen.getByText('Logo')).toBeInTheDocument()
})

it.each([
  ['![Plan](/srv/plan.png)', 'Plan'],
  ['![](out/plan%20b.png)', 'plan b.png'],
  ['![](file:///srv/plan%20c.png)', 'plan c.png'],
  ['![](javascript:alert(1))', 'Picture'],
  ['![Dot](data:image/png;base64,AAAA)', 'Dot'],
])('names a picture that is not on the web, and asks for nothing: %s', (text, name) => {
  const { container } = render(<Markdown>{text}</Markdown>)
  expect(screen.getByText(name)).toBeInTheDocument()
  expect(container.querySelector('img')).toBeNull()
})

it('keeps a file address for a picture only, never for a link', () => {
  render(<Markdown>{'[notes](file:///srv/notes.md)'}</Markdown>)
  expect(screen.getByText('notes')).toHaveAttribute('href', '')
})
