import { beforeEach, expect, it } from 'vitest'
import type { ConversationItem } from './api/types'
import { confirmed, newestSeq, useOutbox } from './outbox'

const KEY = 'a/s1'
beforeEach(() => useOutbox.setState({ sent: {} }))

/** Items in order, `step` apart: '>' and words is a prompt, else a reply. */
const list = (lines: string[], step = 16): ConversationItem[] =>
  lines.map((line, n) =>
    line.startsWith('>')
      ? { seq: (n + 1) * step, kind: 'prompt', text: line.slice(1) }
      : { seq: (n + 1) * step, kind: 'reply', text: line },
  )
const old = (lines: string[]) => ({ items: list(lines, 1000), numbering: 'old' })
const anew = (lines: string[]) => ({ items: list(lines), numbering: 'new' })

/** Sends `text` with `items` shown (its request answered). */
function send(text: string, shown: { items: ConversationItem[]; numbering?: string | null }) {
  const { add, settle } = useOutbox.getState()
  const id = add(KEY, text, newestSeq(shown.items), false, false, undefined, shown.numbering)
  settle(KEY, id)
  return id
}
const waiting = () => useOutbox.getState().sent[KEY] ?? []
/** The messages confirmed by these items, as the lines (from 1) of the prompts that did. */
const found = (shown: { items: ConversationItem[]; numbering?: string | null }) => {
  const done = confirmed(waiting(), shown.items, shown.numbering)
  return waiting().map((m) => (done.has(m.id) ? shown.items.findIndex((i) => i.seq === done.get(m.id)) + 1 : null))
}

it('does not take an older prompt with the same words for the message, the numbers gone up or down', () => {
  for (const step of [16, 5000]) {
    useOutbox.setState({ sent: {} })
    const before = old(['>continue', 'ok'])
    send('continue', before)
    const without = { items: list(['>continue', 'ok', 'still working'], step), numbering: 'new' }
    useOutbox.getState().renumber(KEY, before, without)
    expect(found(without)).toEqual([null])
    expect(found({ ...without, items: list(['>continue', 'ok', 'still working', '>continue'], step) })).toEqual([4])
  }
})

it('finds the message among many prompts with its words, written out in turn', () => {
  const said = ['>continue', '>done', '>continue', '>done']
  const before = old(said)
  send('continue', before)
  const after = anew([...said, '>continue', 'ok'])
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([5])
})

it('confirms words never said before wherever they are', () => {
  const before = old(['>Plan the launch', 'ok'])
  send('and deploy', before)
  const after = anew(['>Plan the launch', 'ok', '>and deploy'])
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([3])
})

it('says nothing was delivered where the new items have none of those shown before: only a later prompt confirms it', () => {
  const before = old(['>Plan the launch', 'ok'])
  send('and deploy', before)
  const after = anew(['>and deploy', 'deployed', 'something else']) // said long before what was shown, for all that is known
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([null])
  expect(found(anew(['>and deploy', 'deployed', 'something else', '>and deploy']))).toEqual([4])
})

it('says nothing was delivered where the new items lack older prompts with its words: only a later one confirms it', () => {
  const before = old(['>continue', 'a', '>continue', 'b', '>continue', 'c'])
  send('continue', before)
  const after = anew(['b', '>continue', 'c', '>continue']) // fewer of them than there were: which is it?
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([null])
  expect(found(anew(['b', '>continue', 'c', '>continue', '>continue']))).toEqual([5])
})

it('does not count prompts from before what was shown, when the new items reach further back', () => {
  const before = old(['the third part', '>go on', 'the fourth part'])
  send('continue', before)
  const after = anew(['>continue', 'the first part', '>continue', 'the third part', '>go on', 'the fourth part'])
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([null])
  expect(found(anew([...after.items.map((i) => (i.kind === 'prompt' ? '>' : '') + i.text), '>continue']))).toEqual([7])
})

// Three items in a row are found at an earlier place too, whose prompts would count for those shown.
it('takes the last place where what was shown is found whole, when the same few prompts were said over and over', () => {
  const said = ['>continue', '>done', '>continue', '>done']
  const before = old(said)
  send('continue', before)
  const after = anew([...said, ...said])
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([null])
  expect(found(anew([...said, ...said, '>continue']))).toEqual([9])
})

it('goes by the longer agreement: what was shown in the new items, or the new ones in what was shown', () => {
  const shown = ['>Plan the launch', '>continue', '>done', '>continue', '>done', 'ok', 'all done']
  const before = old(shown)
  send('continue', before)
  const said = ['>continue', '>done', '>continue', 'long ago', ...shown] // its first three are in what was shown, too
  const after = anew(said)
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([null])
  expect(found(anew([...said, '>continue']))).toEqual([12])
})

it('sent twice, the first confirmed: the second waits for the prompt after that one', () => {
  const start = old(['>Plan the launch'])
  send('continue', start)
  send('continue', start)
  const before = old(['>Plan the launch', '>continue'])
  useOutbox.getState().confirm(KEY, confirmed(waiting(), before.items, before.numbering))
  const after = anew(['>Plan the launch', '>continue', 'ok'])
  useOutbox.getState().renumber(KEY, before, after)
  expect(waiting()).toHaveLength(1) // what confirmed the first was an item of the old numbers
  expect(found(after)).toEqual([null])
  expect(found(anew(['>Plan the launch', '>continue', 'ok', '>continue']))).toEqual([4])
})

it('counts one confirmed by the last items shown, though nothing had said so yet', () => {
  const start = old(['>Plan the launch'])
  send('continue', start)
  send('continue', start)
  const after = anew(['>Plan the launch', '>continue', 'ok'])
  useOutbox.getState().renumber(KEY, old(['>Plan the launch', '>continue']), after)
  expect(waiting()).toHaveLength(1)
  expect(found(after)).toEqual([null])
})

it('two equal ones waiting go in order', () => {
  const before = old(['>continue', 'ok'])
  send('continue', before)
  send('continue', before)
  const after = anew(['>continue', 'ok', '>continue', '>continue'])
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([3, 4])
})

it('knows its words as recorded otherwise: pasted, wrapped in tags', () => {
  const before = old(['><pasted_content id="1">\nfirst\nline\n</pasted_content>', 'ok'])
  send('first\nline', before)
  const after = anew(['><pasted_content id="2">\nfirst\nline\n</pasted_content>', 'ok'])
  useOutbox.getState().renumber(KEY, before, after)
  expect(found(after)).toEqual([null])
})

// The new items are read, and the messages moved to their numbers, a moment before the page draws them.
it('confirms nothing by items of another numbering than the message waits in, whichever is there first', () => {
  const before = old(['>continue', 'ok'])
  send('continue', before)
  const after = anew(['>continue', 'ok', '>continue'])
  expect(found(after)).toEqual([null]) // the items first
  useOutbox.getState().renumber(KEY, before, after)
  expect(found({ ...before, items: [...before.items, { seq: 3000, kind: 'prompt', text: 'continue' }] })).toEqual([null]) // the message first
  expect(found(after)).toEqual([3])
})

it('moves a message once, however often the new items are read before they are shown', () => {
  const before = old(['>continue', 'ok'])
  send('continue', before)
  const after = anew(['>continue', 'ok'])
  useOutbox.getState().renumber(KEY, before, after)
  const moved = waiting()
  useOutbox.getState().renumber(KEY, before, anew(['>continue', 'ok', '>continue']))
  expect(waiting()).toEqual(moved)
  // Numbered anew once more meanwhile: nothing tells where it was, so only a later prompt confirms it.
  const third = { items: list(['>continue', 'ok', '>continue']), numbering: 'third' }
  useOutbox.getState().renumber(KEY, before, third)
  expect(found(third)).toEqual([null])
})

it('finds a message in another conversation the agent started, numbered on its own', () => {
  send('and the budget?', old(['>Plan the launch', 'ok']))
  const other = anew(['>/clear', '>and the budget?'])
  expect(found(other)).toEqual([null])
  useOutbox.getState().renumber(KEY, undefined, other)
  expect(found(other)).toEqual([2])
})

it('keeps a message sent before its daemon said a numbering as it is, and one that failed', () => {
  const before = { items: list(['>Plan the launch']) }
  send('and deploy', before)
  expect(found({ items: list(['>Plan the launch', '>and deploy']), numbering: 'new' })).toEqual([2])
  const failed = send('continue', before)
  useOutbox.getState().fail(KEY, failed, 'busy')
  useOutbox.getState().renumber(KEY, old(['>Plan the launch']), anew(['>Plan the launch']))
  expect(waiting().map((m) => m.failed)).toEqual([undefined, 'busy'])
})
