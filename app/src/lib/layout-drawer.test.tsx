import { act, render, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { openLayers, resetBackStack } from '@/components/ui/back-stack'
import { Drawer } from '@/components/ui/drawer'
import { drawerDepth, useDrawerHistory, useLayoutDrawer } from './layout-drawer'

// The phone's two levels: the list's drawer, and the sidebar over it. Each has its own history entry, so Back
// closes one level at a time; closed another way, both entries are taken back at once.
const state = () => useLayoutDrawer.getState()

beforeEach(() => {
  resetBackStack()
  history.replaceState(null, '', location.href)
  useLayoutDrawer.setState({ open: false, sidebarOpen: false })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('the level stack', () => {
  it('counts the levels open; closing the list’s drawer closes the sidebar over it', () => {
    expect(drawerDepth(state())).toBe(0)
    act(() => state().setOpen(true))
    expect(drawerDepth(state())).toBe(1)
    act(() => state().setSidebarOpen(true))
    expect(drawerDepth(state())).toBe(2)
    act(() => state().setOpen(false))
    expect(state().sidebarOpen).toBe(false)
    expect(drawerDepth(state())).toBe(0)
  })

  it('a sidebar asked open with the list’s drawer shut is no level', () => {
    act(() => state().setSidebarOpen(true))
    expect(drawerDepth(state())).toBe(0)
  })
})

describe('the pull, handed over by two drawers', () => {
  // As the shell and the list's layout have them: the same drawer of the shell's holds the sidebar alone, then over the list's.
  const Shell = ({ narrow }: { narrow: boolean }) => (
    <Drawer drawer open={false} onOpenChange={() => {}} onPull={narrow ? state().setSidebarPull : state().setPull} label="Navigation">
      sidebar
    </Drawer>
  )
  const List = ({ narrow }: { narrow: boolean }) => (
    <Drawer drawer={narrow} open={false} onOpenChange={() => {}} onPull={state().setPull} label="Sessions">
      list
    </Drawer>
  )
  const drawn = () => {
    const shell = render(<Shell narrow={false} />)
    const list = render(<List narrow={false} />)
    return {
      shell: (narrow: boolean) => shell.rerender(<Shell narrow={narrow} />),
      list: (narrow: boolean) => list.rerender(<List narrow={narrow} />),
    }
  }

  it.each(['the list first', 'the shell first'])('folded, %s: the list’s is there, and the sidebar’s over it', (first) => {
    const { shell, list } = drawn()
    const alone = state().pull
    expect(alone).not.toBeNull()
    for (const part of first === 'the list first' ? [list, shell] : [shell, list]) part(true)
    expect(state().pull).not.toBeNull()
    expect(state().pull).not.toBe(alone)
    expect(state().sidebarPull).not.toBeNull()
  })

  it.each(['the list first', 'the shell first'])('unfolded, %s: the sidebar’s alone is there, and none over a list', (first) => {
    const { shell, list } = drawn()
    for (const part of [shell, list]) part(true)
    const lists = state().pull
    for (const part of first === 'the list first' ? [list, shell] : [shell, list]) part(false)
    expect(state().pull).not.toBeNull()
    expect(state().pull).not.toBe(lists)
    expect(state().sidebarPull).toBeNull()
  })

  it('a drawer that goes takes its own away', () => {
    const shell = render(<Shell narrow={false} />)
    shell.unmount()
    expect(state().pull).toBeNull()
  })
})

describe('Back, a level at a time', () => {
  // The levels are layers of the back stack (`components/ui/back-stack.ts`, tested there for the history
  // itself); here, that each level is one and Back closes the right one.
  const pressBack = async () => {
    const popped = new Promise<void>((done) => window.addEventListener('popstate', () => setTimeout(done, 0), { once: true }))
    history.back()
    await act(() => popped)
  }

  it('pushes an entry per level; Back closes the sidebar, then the list’s drawer', async () => {
    const pushed = vi.spyOn(history, 'pushState')
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    expect(pushed).toHaveBeenCalledTimes(2)
    expect(openLayers()).toBe(2)
    await pressBack()
    expect(state()).toMatchObject({ open: true, sidebarOpen: false })
    await pressBack()
    expect(state().open).toBe(false)
    expect(pushed).toHaveBeenCalledTimes(2) // nothing pushed again on the way down
  })

  it('both closed another way (a layout picked, Esc twice in a frame): both entries taken back in one go', () => {
    vi.useFakeTimers()
    vi.spyOn(history, 'pushState')
    const go = vi.spyOn(history, 'go').mockImplementation(() => {})
    const back = vi.spyOn(history, 'back').mockImplementation(() => {})
    renderHook(() => useDrawerHistory(true))
    act(() => state().setOpen(true))
    act(() => state().setSidebarOpen(true))
    act(() => state().setOpen(false))
    vi.advanceTimersByTime(100)
    expect(go).toHaveBeenCalledWith(-2)
    expect(back).not.toHaveBeenCalled()
  })

  it('inactive (the panes docked): no level, no entry', () => {
    const pushed = vi.spyOn(history, 'pushState')
    renderHook(() => useDrawerHistory(false))
    act(() => state().setOpen(true))
    expect(pushed).not.toHaveBeenCalled()
    expect(openLayers()).toBe(0)
  })
})
