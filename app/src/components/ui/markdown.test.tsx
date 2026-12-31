import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { Markdown, MarkdownFile } from './markdown'
import { PlacedPictures } from './markdown-image'
import { FileLinks } from './markdown-link'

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

const FILES = ['notes.md', 'out/a%20b.md', '/srv/notes.md#L3', 'file:///srv/notes.md', 'notes.md:12', '~/notes.md']

it.each(FILES)('a link to a file (%s) is plain text where nothing opens it, never an address of the app', (link) => {
  const { container } = render(<Markdown>{`see [notes](${link})`}</Markdown>)
  expect(screen.getByText('see notes')).toBeInTheDocument()
  expect(container.querySelector('a, button')).toBeNull()
})

it.each(FILES)('a link to a file (%s) is a button that opens it as the text has it', (link) => {
  const open = vi.fn()
  render(
    <FileLinks value={open}>
      <Markdown>{`see [notes](${link})`}</Markdown>
    </FileLinks>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'notes' }))
  expect(open.mock.calls).toEqual([[link]])
})

it('leaves links to the web, a quote’s links and other schemes as they were', () => {
  render(
    <FileLinks value={vi.fn()}>
      <Markdown>{'[web](https://example.com/a.md) [bad](javascript:alert(1))\n\n> [quoted](notes.md)'}</Markdown>
    </FileLinks>,
  )
  expect(screen.getByRole('link', { name: 'web' })).toHaveAttribute('href', 'https://example.com/a.md')
  expect(screen.getByText('bad')).toHaveAttribute('href', '')
  expect(screen.queryByRole('button')).toBeNull()
})

it.each(['[![Plan](plan.png)](notes.md)', '[**![Plan](plan.png)**](notes.md)'])(
  'a picture in a link to a file is its own button, not one inside another: %s',
  (text) => {
    const open = vi.fn()
    render(
      <PlacedPictures value={(src) => <button type="button">{src}</button>}>
        <FileLinks value={open}>
          <Markdown>{text}</Markdown>
        </FileLinks>
      </PlacedPictures>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'plan.png' }))
    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(open).not.toHaveBeenCalled()
  },
)

it('does not keep what a Markdown file was parsed into once it closes', () => {
  const before = parses.count
  const text = 'A file, *closed* again.'
  render(<MarkdownFile>{text}</MarkdownFile>).unmount()
  render(<MarkdownFile>{text}</MarkdownFile>)
  expect(parses.count - before).toBe(2)
})

it('a Markdown file loads nothing from the web and opens no other file; its links to the web stay', () => {
  const place = vi.fn()
  const { container } = render(
    <PlacedPictures value={place}>
      <FileLinks value={vi.fn()}>
        <MarkdownFile>
          {'![Chart](https://example.com/c.png) ![Map](//example.com/m.png) ![](/srv/d.png) [other](b.md) [web](https://example.com)'}
        </MarkdownFile>
      </FileLinks>
    </PlacedPictures>,
  )
  expect(container.querySelector('img, button')).toBeNull()
  expect(screen.getByText('Chart')).toBeInTheDocument()
  expect(screen.getByText('Map')).toBeInTheDocument()
  expect(place).not.toHaveBeenCalled()
  expect(screen.getByRole('link', { name: 'web' })).toHaveAttribute('target', '_blank')
})
