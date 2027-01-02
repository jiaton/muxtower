import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TALL_PHONE_QUERY } from '@/lib/use-media-query'
import { LAYER_MARK, openLayers } from './back-stack'
import { Button } from './button'
import { Dialog, DialogContent, DialogFoot, DialogTrigger } from './dialog'
import { SuggestInput } from './suggest-input'

function Editing() {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('saved')
  const [draft, setDraft] = useState(name)
  return (
    <>
      <Button onClick={() => (setDraft(name), setOpen(true))}>Rename</Button>
      <p>Name: {name}</p>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent title="Rename">
          <SuggestInput
            aria-label="Name"
            value={draft}
            onValueChange={setDraft}
            suggestions={[{ value: 'saved one' }, { value: 'saved two' }]}
          />
          <Button onClick={() => (setName(draft), setOpen(false))}>Save</Button>
        </DialogContent>
      </Dialog>
    </>
  )
}

it('Esc closes a list open inside a dialog first, then the dialog, its edits dropped', () => {
  render(<Editing />)
  const opener = screen.getByRole('button', { name: 'Rename' })
  opener.focus()
  fireEvent.click(opener)
  const field = screen.getByRole('combobox', { name: 'Name' })
  field.focus()
  fireEvent.change(field, { target: { value: 'saved t' } })
  expect(field).toHaveAttribute('aria-expanded', 'true')

  fireEvent.keyDown(field, { key: 'Escape' }) // the list
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  expect(field).toHaveAttribute('aria-expanded', 'false')

  fireEvent.keyDown(field, { key: 'Escape' }) // the dialog
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByText('Name: saved')).toBeInTheDocument() // nothing kept
})

it('puts a title icon before the title, the dialog still named by the title alone', () => {
  render(
    <Dialog open>
      <DialogContent title="Team · acme/billing" titleIcon={<span aria-hidden data-testid="dot" />} description="billing lead">
        <p>Body</p>
      </DialogContent>
    </Dialog>,
  )
  const dialog = screen.getByRole('dialog', { name: 'Team · acme/billing' })
  expect(screen.getByRole('heading', { name: 'Team · acme/billing' }).firstElementChild).toBe(screen.getByTestId('dot'))
  expect(dialog).toHaveAccessibleDescription('billing lead')
})

it('has a button on the title line, before the close button, the dialog still named by the title alone', () => {
  const add = vi.fn()
  render(
    <Dialog open>
      <DialogContent title="Triggers" actions={<Button onClick={add}>New</Button>}>
        <Button>In the body</Button>
      </DialogContent>
    </Dialog>,
  )
  const dialog = screen.getByRole('dialog', { name: 'Triggers' })
  expect(within(dialog).getAllByRole('button').map((b) => b.getAttribute('aria-label') ?? b.textContent)).toEqual(['New', 'Close', 'In the body']) // prettier-ignore
  fireEvent.click(screen.getByRole('button', { name: 'New' }))
  expect(add).toHaveBeenCalledOnce()
})

describe('Back closes the top-most overlay', () => {
  // The back stack itself is `back-stack.test.ts`'s; here, that every dialog is a layer of it.
  const pressBack = async () => {
    const popped = new Promise<void>((done) => window.addEventListener('popstate', () => setTimeout(done, 0), { once: true }))
    history.back()
    await act(() => popped)
  }
  beforeEach(() => history.replaceState(null, '', location.href))

  it('a controlled dialog: Back closes it, through its own onOpenChange, and the page stays', async () => {
    render(<Editing />)
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    expect(openLayers()).toBe(1)
    await pressBack()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getByRole('button', { name: 'Rename' })).toBeInTheDocument()
    expect(openLayers()).toBe(0)
  })

  it('an uncontrolled one (opened by its trigger) too', async () => {
    render(
      <Dialog>
        <DialogTrigger>Open</DialogTrigger>
        <DialogContent title="Details">
          <p>Body</p>
        </DialogContent>
      </Dialog>,
    )
    expect(openLayers()).toBe(0) // shut: no layer, no entry
    fireEvent.click(screen.getByRole('button', { name: 'Open' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    await pressBack()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('a dialog opened from a dialog: Back closes the inner one, then the outer', async () => {
    function Nested() {
      const [inner, setInner] = useState(false)
      return (
        <Dialog open>
          <DialogContent title="Sheet">
            <Button onClick={() => setInner(true)}>Preview</Button>
            <Dialog open={inner} onOpenChange={setInner}>
              <DialogContent title="Preview">
                <p>Large</p>
              </DialogContent>
            </Dialog>
          </DialogContent>
        </Dialog>
      )
    }
    render(<Nested />)
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(openLayers()).toBe(2)
    await pressBack()
    expect(screen.queryByRole('dialog', { name: 'Preview' })).toBeNull()
    expect(screen.getByRole('dialog', { name: 'Sheet' })).toBeInTheDocument()
    expect(openLayers()).toBe(1)
  })

  it('closed by its X: its entry taken back', async () => {
    render(<Editing />)
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    const popped = new Promise<void>((done) => window.addEventListener('popstate', () => done(), { once: true }))
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    await act(() => popped)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect((history.state as Record<string, unknown> | null)?.[LAYER_MARK]).toBeUndefined()
  })

  it('a dialog that is a page of its own (back={false}) is no layer', () => {
    const pushed = vi.spyOn(history, 'pushState')
    render(
      <Dialog open>
        <DialogContent title="Todo" back={false}>
          <p>Tasks</p>
        </DialogContent>
      </Dialog>,
    )
    expect(pushed).not.toHaveBeenCalled()
    expect(openLayers()).toBe(0)
    pushed.mockRestore()
  })

  it('a dialog that refuses to close (busy with its action): Back gives it a fresh entry, so the next Back does not leave either', async () => {
    function Busy() {
      return (
        <Dialog open onOpenChange={() => {}}>
          <DialogContent title="Continue">
            <p>Starting…</p>
          </DialogContent>
        </Dialog>
      )
    }
    render(<Busy />)
    const base = history.length
    await pressBack()
    await waitFor(() => expect(openLayers()).toBe(1))
    expect(screen.getByRole('dialog', { name: 'Continue' })).toBeInTheDocument()
    expect((history.state as Record<string, unknown> | null)?.[LAYER_MARK]).toBeGreaterThan(0) // on a fresh entry
    expect(history.length).toBe(base) // the popped one replaced, nothing piled up
    await pressBack()
    await waitFor(() => expect((history.state as Record<string, unknown> | null)?.[LAYER_MARK]).toBeGreaterThan(0))
    expect(screen.getByRole('dialog', { name: 'Continue' })).toBeInTheDocument()
    expect(openLayers()).toBe(1)
  })
})

describe('the foot of a long form', () => {
  const real = window.matchMedia
  afterEach(() => void (window.matchMedia = real))

  /** A phone whose keyboard comes and goes: gives what has the page's height change, and how many ask for it. */
  function phone(tall: boolean) {
    const told = new Set<() => void>()
    window.matchMedia = ((query: string) => ({
      get matches() {
        return query === TALL_PHONE_QUERY && tall
      },
      addEventListener: (_: string, on: () => void) => query === TALL_PHONE_QUERY && told.add(on),
      removeEventListener: (_: string, on: () => void) => told.delete(on),
    })) as unknown as typeof window.matchMedia
    return { asked: () => told.size, keyboard: (open: boolean) => act(() => ((tall = !open), told.forEach((on) => on()))) }
  }
  const foot = () => screen.getByRole('button', { name: 'Create' }).closest('[data-dialog-foot]')!
  const form = (
    <DialogFoot>
      <Button>Create</Button>
    </DialogFoot>
  )

  it('stays at the lower edge on a phone, and goes along with the form while a keyboard is open', () => {
    const { keyboard } = phone(true)
    render(form)
    expect(foot()).toHaveClass('sticky', 'bottom-0')
    keyboard(true)
    expect(foot()).not.toHaveClass('sticky')
    expect(foot().className).not.toMatch(/after:|z-10/)
    keyboard(false)
    expect(foot()).toHaveClass('sticky', 'bottom-0')
  })

  it('goes along with the form anywhere else', () => {
    phone(false)
    render(form)
    expect(foot()).not.toHaveClass('sticky')
  })

  it('asks for the page’s height only while it is there', () => {
    const { asked } = phone(true)
    const { unmount } = render(form)
    expect(asked()).toBe(1)
    unmount()
    expect(asked()).toBe(0)
  })
})
