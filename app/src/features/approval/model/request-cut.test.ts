import { describe, expect, it } from 'vitest'
import type { PendingAction } from '@/lib/api/types'
import { cutShort, leftOutMark, leftOutWords, offersApprove, opensToReview, requestText } from './request-cut'

const bash: PendingAction = {
  state: 'needs_permission',
  tool_name: 'Bash',
  detail: 'npm test',
  recommended: '1',
  questions: [],
  options: [
    { key: '1', label: 'Yes' },
    { key: '2', label: 'No' },
  ],
}
const cut = (pending: Partial<PendingAction>, fits = true) => opensToReview({ ...bash, ...pending }, fits)

describe('whether a request is opened to review instead of approved from its row', () => {
  it('a whole one that fits is approved there; one that does not fit is not', () => {
    expect(cut({})).toBe(false)
    expect(cut({}, false)).toBe(true)
  })

  it.each([
    ['4000 characters', { detail: 'x'.repeat(4000), detail_left_out: null }, false],
    ['4001 characters, from a daemon that counts', { detail: `${'x'.repeat(4000)}…`, detail_left_out: 1 }, true],
    ['4001 characters, from an older daemon', { detail: `${'x'.repeat(4000)}…` }, true],
    ['the same through a hub that fills the field in', { detail: `${'x'.repeat(4000)}…`, detail_left_out: null }, true],
    ['the count alone', { detail: 'npm test', detail_left_out: 12 }, true],
    ['a detail cut off the screen', { detail: 'npm test -- --grep "pay…' }, true],
    ['blank lines after the cut', { detail: 'npm test…\n\n' }, true],
  ])('left out by the daemon: %s', (_, pending, expected) => expect(cut(pending)).toBe(expected))

  it.each([
    ['a permission without its words', { detail: null }],
    ['a plan without its text', { state: 'plan_review', tool_name: null, detail: null }],
    ['words that are blank', { detail: ' \n ' }],
    ["the agent's notice only", { tool_name: null, detail: 'Claude needs your permission', detail_is_notice: true }],
  ] as const)('nothing of it is known: %s', (_, pending) => {
    expect(cut(pending)).toBe(true)
    expect(requestText({ ...bash, ...pending })).toBeNull()
  })

  it('an edit that shows its path is whole, as any other text', () => {
    expect(cut({ tool_name: 'Edit', detail: '/srv/made-up/shop-api/src/payments/client.ts' })).toBe(false)
    expect(cut({ tool_name: 'NotebookEdit', detail: '{\n "cell": "a' }, false)).toBe(true)
  })
})

it('the text is as it came, but for what is blank at its very end', () => {
  const detail = '\n  make  all\n\n\tmake   test'
  expect(requestText({ ...bash, detail: `${detail}\n  \n` })).toBe(detail)
})

it.each([
  ['across attempts.', 'across attempts…'],
  ['and so on...', 'and so on…'],
  ['and so on… ', 'and so on…'],
  ['make a\n\n', 'make a\n\n…'],
  ['npm test', 'npm test…'],
])('cut after %j there is one ellipsis, and no dot before it', (text, shown) => expect(cutShort(text)).toBe(shown))

it('a text that came cut ends in one ellipsis; a whole one keeps its dots', () => {
  expect(requestText({ ...bash, detail: 'across attempts.…' })).toBe('across attempts…')
  expect(requestText({ ...bash, detail: 'across attempts.…', detail_left_out: 3 })).toBe('across attempts…')
  expect(requestText({ ...bash, detail: 'ls ..' })).toBe('ls ..')
})

it('the mark where the missing part was', () => {
  const mark = (pending: Partial<PendingAction>) => leftOutMark({ ...bash, ...pending })
  expect(mark({})).toBeNull()
  expect(mark({ detail_left_out: 1234 })).toBe('1,234 characters not shown')
  expect(mark({ detail_left_out: 1 })).toBe('1 character not shown')
  expect(mark({ detail: 'npm test…' })).toBe('the end is not shown')
  const question = { question: 'Which?', header: null, multi_select: false, free_text: false, options: [] }
  expect(mark({ detail: 'Which…', questions: [question] })).toBeNull() // the form shows them whole
})

it('approve is offered only for a recommended choice out of a whole list', () => {
  expect(offersApprove(bash)).toBe(true)
  expect(offersApprove({ ...bash, recommended: null })).toBe(false)
  expect(offersApprove({ ...bash, recommended: '9' })).toBe(false)
  expect(offersApprove({ ...bash, more_choices: true })).toBe(false)
  expect(offersApprove({ ...bash, options: [] })).toBe(false)
})

describe('what the opened session says is missing', () => {
  const words = (pending: Partial<PendingAction>, terminal = true) => leftOutWords({ ...bash, ...pending }, terminal)
  it('how much, and where the rest is', () => {
    expect(words({ detail_left_out: 1234 })).toBe('1,234 characters are not shown. Read them in the terminal.')
    expect(words({ detail_left_out: 1 })).toBe('1 character is not shown. Read it in the terminal.')
    expect(words({ detail: 'npm test…' })).toBe('The end is not shown. Read it in the terminal.')
  })
  it('without a terminal, only that it is missing', () => {
    expect(words({ detail_left_out: 1234 }, false)).toBe('1,234 characters are not shown.')
    expect(words({ detail: 'npm test…' }, false)).toBe('The end is not shown.')
  })
  it('nothing of a whole one, nor of questions, which the form shows whole', () => {
    expect(words({})).toBeNull()
    const question = { question: 'Which?', header: null, multi_select: false, free_text: false, options: [] }
    expect(words({ detail: 'Which…', detail_left_out: 9, questions: [question] })).toBeNull()
  })
})
