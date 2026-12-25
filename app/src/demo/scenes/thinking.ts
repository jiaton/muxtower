import type { ConversationItem } from '@/lib/api/types'
import { ago, prompt, reply, tool } from './session'

// `?thoughts=<n>`: "Plan the launch" ends with a turn of n tool calls, a thought before each (how much of the
// conversation thoughts take, e2e). Made-up and deterministic.

const STEPS: [thought: string, more: string, name: string, on: string][] = [
  ['The checklist says prices come from the API now', 'So the page must not keep its own table. I read the page first.', 'Read', 'src/pricing/page.tsx'],
  ['Two places still name the old table', 'One is the fallback, which should stay. The other looks forgotten.', 'Grep', 'PRICE_TABLE'],
  ['The fallback has to stay, for when the API is slow; only the second use can go, and its test with it', 'I check who imports it before I take it out.', 'Edit', 'src/pricing/region.ts'],
  ['That could change the rounding for yen', 'Yen has no cents, so a step of 0.01 would be wrong there.', 'Read', 'src/pricing/round.ts'],
  ['The tests cover euros and dollars only', 'I add yen and one more currency without cents.', 'Edit', 'src/pricing/round.test.ts'],
  ['Now see whether it all still passes', 'The whole pricing folder, not only the file I changed.', 'Bash', 'npm test -- pricing'],
] // prettier-ignore

const step = (i: number) => STEPS[i % STEPS.length]!

/** The whole of a thought of that turn, by its id. */
export function wholeThought(id: string): string | undefined {
  const n = /^thought-(\d+)$/.exec(id)?.[1]
  if (n === undefined) return undefined
  const [line, more] = step(Number(n))
  return `${line}.\n\n${more}`
}

/** `items` and that turn after them. */
export function thoughtful(n: number, items: ConversationItem[]): ConversationItem[] {
  let seq = items.at(-1)?.seq ?? 0
  const out = [...items, prompt(++seq, { text: 'Take the old price table out of the page, and check the rounding.', at: ago(6) })]
  for (let i = 0; i < n; i++) {
    const [line, , tool_name, on] = step(i)
    out.push({ seq: ++seq, kind: 'thinking', text: line.length > 80 ? `${line.slice(0, 79)}…` : line, status: 'done', thought: `thought-${i}`, at: ago(5) } as ConversationItem) // prettier-ignore
    out.push(tool(++seq, { tool_name, text: on, status: 'done', at: ago(5) }))
  }
  out.push(
    reply(++seq, {
      text: 'The page reads its prices from the API alone, and yen rounds to whole yen. All pricing tests pass.',
      at: ago(4),
    }),
  )
  return out
}
