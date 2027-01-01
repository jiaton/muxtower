import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useDaemonsStore } from '@/lib/daemons/store'
import { wrapper } from '@/test/render'
import { fakeHub, session } from '../test/hub'
import { at, NOW } from '../test/timers'
import { FreshNow } from './fresh-now'

beforeEach(() => {
  useDaemonsStore.setState({ daemons: [] })
  vi.useFakeTimers({ toFake: ['Date'], now: NOW })
})
afterEach(() => void vi.useRealTimers())

it.each([
  [false, 'You wrote to writer 10 minutes ago. Start it fresh now?'],
  [true, 'writer was last active 10 minutes ago. Start it fresh now?'],
])('says "you wrote" only where that is kept (only active: %s)', async (onlyActive, words) => {
  const hub = fakeHub('box', { sessions: [session('writer')] })
  const Wrapper = wrapper()
  const onConfirm = vi.fn()
  const progress = { isPending: false, error: null }
  const wroteAt = at(14, 10).toISOString()
  render(
    <Wrapper>
      <FreshNow
        trigger="notes"
        daemonId={hub.id}
        sessionId="writer"
        {...{ wroteAt, onlyActive, progress }}
        onConfirm={onConfirm}
        onCancel={vi.fn()}
      />
    </Wrapper>,
  )
  expect(await screen.findByText(words)).toBeInTheDocument()
  expect(screen.getByRole('alertdialog', { name: 'Run notes now?' })).toBeInTheDocument()
  // a stray Enter right after it opened clears nothing
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus()
  fireEvent.keyDown(document.activeElement!, { key: 'Enter', code: 'Enter' })
  expect(onConfirm).not.toHaveBeenCalled()
})
