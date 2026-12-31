import type { ConversationItem, LinkedFile } from '@/lib/api/types'
import { ago, reply } from './scenes/session'
import type { World } from './world'
import billingVat from './assets/billing-vat.png?url'
import upgradeFlow from './assets/upgrade-flow.webm?url'

/** `?files`: the launch conversation ends with a reply that links files, one of each kind a tap may meet (e2e,
 *  screenshots). All made up. */
export const LINKING = 'plan-launch'

const FOLDER = '/home/dev/code/web-app'

const PRICE = `import type { Plan } from './plans'

/** The price a customer sees: with VAT where their country has it. */
export function formatPrice(plan: Plan, vatRate = 0): string {
  const cents = Math.round(plan.netCents * (1 + vatRate))
  const price = new Intl.NumberFormat('en', { style: 'currency', currency: plan.currency }).format(cents / 100)
  return vatRate > 0 ? \`\${price} incl. VAT\` : price
}
`
const LINES = Array.from(
  { length: 40 },
  (_, i) => `export const PLAN_${i + 1} = { netCents: ${900 + i * 100}, currency: 'EUR' } as const\n`,
)

const CHECKLIST = `# Launch checklist

Everything that has to be true before the switch is turned.

| What | Who | State |
| --- | --- | --- |
| Prices with VAT | web-app | done |
| Upgrade emails | shop-api | in review |

- [x] Billing tests pass
- [ ] Status page has the maintenance note

![Funnel](https://example.com/funnel.png)

The plan is in [plan.md](plan.md), the tracker [on the web](https://example.com/launch).
`

const file = (path: string, size: number, kind: LinkedFile['kind'], media_type: string | null = null): LinkedFile => ({
  path: `${FOLDER}/${path}`,
  name: path.split('/').pop()!,
  size,
  max_size: 25 * 1024 * 1024,
  kind,
  media_type,
  tag: '0'.repeat(32),
})

/** By the link as the reply has it; one that is not here is no longer there. */
const FILES: Record<string, { file: LinkedFile; content: string | { url: string } }> = {
  'src/billing/price.ts:4': { file: file('src/billing/price.ts', 3100, 'text'), content: PRICE + LINES.join('') },
  'docs/launch-checklist.md': { file: file('docs/launch-checklist.md', 520, 'markdown'), content: CHECKLIST },
  'e2e/shots/billing-vat.png': { file: file('e2e/shots/billing-vat.png', 48_200, 'image', 'image/png'), content: { url: billingVat } },
  'docs/price-list.pdf': { file: file('docs/price-list.pdf', 212_000, 'other'), content: 'made up' },
  'e2e/shots/walkthrough.webm': {
    file: file('e2e/shots/walkthrough.webm', 18_400_000, 'video', 'video/webm'),
    content: { url: upgradeFlow },
  },
}

const TEXT = `The launch page is ready to check:

- the price with VAT: [price.ts](src/billing/price.ts:4)
- what is left to do: [the launch checklist](docs/launch-checklist.md)
- how it looks: [the billing page](e2e/shots/billing-vat.png), [a walkthrough](e2e/shots/walkthrough.webm)
- to send on: [the price list](docs/price-list.pdf)
- the first draft: [draft.md](docs/draft.md)

The tracker is [on the web](https://example.com/launch).`

/** The conversation with that reply at its end; before it, the same words by a helper, whose links open nothing. */
export function linking(items: ConversationItem[]): ConversationItem[] {
  const last = items.at(-1)?.seq ?? 0
  return [
    ...items,
    reply(last + 1, { text: 'A helper’s note: its findings are in [notes.md](docs/notes.md).', at: ago(1), helper: true }),
    reply(last + 2, { text: TEXT, at: ago(1) }),
  ]
}

const refuse = (status: number, detail: string) =>
  new Response(JSON.stringify({ detail }), { status, headers: { 'Content-Type': 'application/json' } })

/** `POST /v1/sessions/{id}/items/{seq}/file` and `/file/content`, as the daemon answers them. */
export async function linkedRoute(world: World, pathname: string, request: Request): Promise<Response | null> {
  const asked = /^\/v1\/sessions\/([^/]+)\/items\/(\d+)\/file(\/content)?$/.exec(pathname)
  if (!asked || request.method !== 'POST') return null
  const { link } = (await request.json()) as { link: string }
  const item = world.items(decodeURIComponent(asked[1]!)).find((i) => i.seq === Number(asked[2]))
  if (item?.kind !== 'reply' || item.helper || !item.text?.includes(`](${link})`)) return refuse(404, 'Not a link in this reply')
  const found = FILES[link]
  if (!found) return refuse(410, `File no longer there (looked in ${FOLDER})`)
  if (!asked[3]) return new Response(JSON.stringify(found.file), { headers: { 'Content-Type': 'application/json' } })
  const content = typeof found.content === 'string' ? found.content : await (await fetch(found.content.url)).arrayBuffer()
  return new Response(content, { headers: { 'Content-Type': 'application/octet-stream' } })
}
