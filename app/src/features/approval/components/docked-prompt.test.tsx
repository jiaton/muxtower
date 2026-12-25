import { expect, it } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { asideWords, barAnswers, keepsComposer, promptTitle } from './docked-prompt'

const base: PendingAction = { state: 'needs_permission', tool_name: null, detail: null, recommended: null, questions: [], options: [] }
const q = (header: string | null) => ({ question: 'Which?', header, multi_select: false, free_text: false, options: [{ label: 'A' }] })

it('says what a prompt asks in a few words, for its line', () => {
  expect(promptTitle({ ...base, tool_name: 'Bash' })).toBe('Allow Bash?')
  expect(promptTitle(base)).toBe('A choice to make')
  expect(promptTitle({ ...base, questions: [q('Retry policy')] })).toBe('Retry policy')
  expect(promptTitle({ ...base, questions: [q(null)] })).toBe('A question')
  expect(promptTitle({ ...base, questions: [q('A'), q('B'), q('C')] })).toBe('3 questions')
  expect(promptTitle({ ...base, kind: 'peer_message', sender: 'builder-7' })).toBe('Message from builder-7')
  expect(promptTitle({ ...base, kind: 'dialog' }, 'Codex')).toBe('Waiting on a Codex dialog')
  expect(promptTitle({ ...base, takes_text: true, login: true })).toBe('A code to type')
  expect(promptTitle({ ...base, state: 'needs_trust' })).toBe('Trust prompt')
})

it('put aside, says which dialog it is and how many options it has', () => {
  const options = (n: number) => Array.from({ length: n }, (_, i) => ({ key: String(i + 1), label: `Option ${i + 1}` }))
  const dialog = { ...base, kind: 'dialog', detail: 'Select model\nIts second line' }
  expect(asideWords({ ...dialog, options: options(5) }, 'Codex')).toEqual({ title: 'Select model', count: '5 options' })
  expect(asideWords({ ...dialog, detail: null, options: options(1) }, 'Codex')).toEqual({
    title: 'Waiting on a Codex dialog',
    count: '1 option',
  })
  expect(asideWords({ ...base, tool_name: 'Bash', detail: 'npm test', options: options(3) })).toEqual({
    title: 'Allow Bash?',
    count: '3 options',
  })
  expect(asideWords({ ...base, questions: [q('Retry policy')] })).toEqual({ title: 'Retry policy', count: '1 option' })
  expect(asideWords({ ...base, questions: [q('A'), q('B')] })).toEqual({ title: '2 questions', count: null })
  expect(asideWords(dialog)).toEqual({ title: 'Select model', count: null }) // its options not read
})

it('is answered by a bar under the terminal only where one option is the whole answer', () => {
  const options = [{ key: '1', label: 'Yes, I trust this folder' }]
  expect(barAnswers({ ...base, state: 'needs_trust', options })).toBe(true)
  expect(barAnswers({ ...base, kind: 'dialog', options })).toBe(true)
  expect(barAnswers(base)).toBe(false) // its options not read
  expect(barAnswers({ ...base, options, takes_text: true, login: true })).toBe(false)
  expect(barAnswers({ ...base, options, questions: [q('A')] })).toBe(false)
  expect(barAnswers({ ...base, options, state: 'error' })).toBe(false)
})

it('says why a turn failed, and leaves the message box to go on with', () => {
  const failed = (kind: string) => ({ ...base, state: 'error', error: { kind, since: '2026-01-05T12:00:00Z' } }) as PendingAction
  expect(promptTitle(failed('login_required'))).toBe('Signed out')
  expect(promptTitle(failed('usage_limit'))).toBe('Usage limit reached')
  expect(promptTitle(failed('from a newer daemon'))).toBe('Its last turn failed')
  expect(promptTitle({ ...base, state: 'error' })).toBe('Its last turn failed') // an older daemon
  expect(keepsComposer(failed('connection'))).toBe(true)
  expect(keepsComposer(base)).toBe(false)
})
