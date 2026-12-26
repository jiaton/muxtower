import { act, fireEvent, render, screen } from '@testing-library/react'
import { RouterProvider, createMemoryHistory, createRootRoute, createRouter } from '@tanstack/react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { wrapper } from '@/test/render'
import { usePalette } from '../store'
import { PaletteHost } from './palette-host'

// The settings' chunk is gone (an update, a cut connection).
const loads = vi.hoisted(() => ({ count: 0 }))
vi.mock('@/features/settings/components/found-settings', () => {
  loads.count += 1
  throw new Error('Importing a module script failed.')
})
afterEach(() => act(() => usePalette.getState().setOpen(false)))

it("a palette whose settings' code does not load has its commands, and no error", async () => {
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  const router = createRouter({ routeTree: createRootRoute({ component: PaletteHost }), history: createMemoryHistory() })
  const Wrapper = wrapper()
  render(
    <Wrapper>
      <RouterProvider router={router} />
    </Wrapper>,
  )
  await act(() => router.load())
  act(() => usePalette.getState().setOpen(true))
  expect(loads.count).toBe(0) // not asked for before something is typed
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'open settings' } })
  await vi.waitFor(() => expect(loads.count).toBeGreaterThan(0))
  await act(() => new Promise((r) => setTimeout(r, 50)))
  expect(screen.getByRole('option', { name: 'Open Settings' })).toBeInTheDocument()
  expect(screen.queryByRole('group', { name: 'Settings' })).toBeNull()
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'shortcuts' } })
  expect(screen.getByRole('option', { name: 'Keyboard shortcuts' })).toBeInTheDocument()
})
