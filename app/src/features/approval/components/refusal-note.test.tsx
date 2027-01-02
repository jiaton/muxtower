import { render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { useRefusals } from '../model/refusal'
import { RefusalNote } from './refusal-note'

afterEach(() => useRefusals.setState({ of: {} }))

it('a turn that failed since is no new request', () => {
  useRefusals.setState({ of: { 'nas/s': { asked: { request_id: 'r1', detail: 'make build' }, answer: 'approve' } } })
  render(<RefusalNote daemonId="nas" sessionId="s" pending={{ state: 'error', detail: 'The API is overloaded' }} place="sheet" />)
  expect(screen.getByText('Already answered. Nothing was sent.')).toBeVisible()
})
