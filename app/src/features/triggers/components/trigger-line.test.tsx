import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { Trigger } from '@/lib/api/types'
import { wrapper } from '@/test/render'
import { examplesFor } from '../model/examples'
import { at, byEvents, NOW, outside, run, timer } from '../test/timers'
import { session } from '../test/hub'
import { ExampleList } from './examples'
import { TriggerLine } from './trigger-line'

const signs = () => [...document.querySelectorAll('svg')].map((s) => /lucide-(alarm-clock|messages-square|webhook)/.exec(s.getAttribute('class') ?? '')?.[1]).filter(Boolean) // prettier-ignore

it('in the list: a clock for a timer, two speech bubbles for what a session does, else a hook', () => {
  const Wrapper = wrapper()
  const line = (trigger: Trigger) => (
    <TriggerLine
      key={trigger.id}
      entry={{ key: trigger.id, daemon: { id: 'd1' } as never, trigger, timers: true }}
      now={NOW.getTime()}
      sessionOf={() => undefined}
      onOpen={vi.fn()}
    />
  )
  render(<Wrapper><ul>{[timer('a'), byEvents('b'), outside('c')].map(line)}</ul></Wrapper>) // prettier-ignore
  expect(signs()).toEqual(['alarm-clock', 'messages-square', 'webhook'])
})

it('beside the examples of the empty page, by their long names', () => {
  const { container } = render(<ExampleList examples={examplesFor({ level: 3 })} onPick={vi.fn()} />)
  expect(signs()).toEqual(['messages-square', 'messages-square', 'alarm-clock', 'alarm-clock', 'alarm-clock'])
  expect(container).toHaveTextContent('When the worker is done, wake the reviewer')
})

it('the name goes first: in a row, what it waits for is said without the session’s long name', () => {
  const Wrapper = wrapper()
  const waits = timer('weekly-notes', {
    session_id: 'docs',
    run: run(2, at(14), { state: 'waiting', result: null, reason: 'not_quiet', handed_at: null }),
  })
  const docs = session('docs', { name: 'API reference pages', owner_wrote_at: at(14, 5).toISOString() })
  const entry = { key: 'a', daemon: { id: 'd1' } as never, trigger: waits, timers: true }
  render(<Wrapper><ul><TriggerLine entry={entry} now={NOW.getTime()} sessionOf={() => docs} onOpen={vi.fn()} /></ul></Wrapper>) // prettier-ignore
  expect(screen.getByText('15:05, once quiet')).toBeInTheDocument()
  expect(screen.queryByText(/API reference pages is quiet/)).toBeNull()
})
