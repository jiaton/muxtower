import { fireEvent, render, screen, within } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, expect, it } from 'vitest'
import { cloudflarePath, funnelPath, LAN_EVERYWHERE, lanPath, proxyPath, tailscalePath, TAILNET_URL } from '@/fixtures/connection'
import type { ConnectionPath, Offers } from '@/lib/api/types'
import { useFallback } from '@/lib/daemons/fallback'
import { useDaemonsStore } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { answered, testClient, wrapper } from '@/test/render'
import { server } from '@/test/server'
import { Connections } from './connections'

const daemon = (name: string, url: string, more: Partial<Daemon> = {}): Daemon => ({ id: name, name, url, token: 'good', ...more })
const answers = (url: string, path: ConnectionPath) => http.get(`${url}/v1/connection`, () => HttpResponse.json(path))
const LAN = 'http://192.168.1.20:8731'
const CF = 'https://mux.acme.example'

/** Shown, and every daemon asked has answered. */
const show = async (...daemons: Daemon[]) => {
  useDaemonsStore.setState({ daemons })
  const client = testClient()
  render(<Connections failures={() => <p>17 failed sign-ins</p>} />, { wrapper: wrapper(client) })
  await answered(client)
}
const row = (name: string) => screen.getAllByRole('listitem').find((li) => li.dataset.connection === name)!
const verdict = (name: string, is: string) => expect(row(name).dataset.verdict).toBe(is)

beforeEach(() => {
  useFallback.setState({ down: {} })
  server.use(http.get('*/v1/nodes', () => HttpResponse.json([])))
})

it('gives every daemon its badge; only a public one opens by itself', async () => {
  server.use(answers(LAN, lanPath()), answers(CF, cloudflarePath()), answers('https://p.acme.example', proxyPath()))
  await show(daemon('desk-mini', LAN), daemon('acme-vps', CF), daemon('acme-proxy', 'https://p.acme.example'))
  verdict('desk-mini', 'unencrypted')
  verdict('acme-vps', 'public')
  verdict('acme-proxy', 'unknown')
  const [mini, vps, proxy] = ['desk-mini', 'acme-vps', 'acme-proxy'].map((n) => within(row(n)).getAllByRole('button')[0])
  expect(mini).toHaveAttribute('aria-expanded', 'false')
  expect(proxy).toHaveAttribute('aria-expanded', 'false')
  expect(vps).toHaveAttribute('aria-expanded', 'true')
  expect(within(row('acme-vps')).getByText('Cloudflare (reported by the proxy)')).toBeInTheDocument()
  expect(within(row('acme-vps')).getByText('17 failed sign-ins')).toBeInTheDocument()
  const hops = within(screen.getByRole('list', { name: 'Path to acme-vps' })).getAllByRole('listitem')
  expect(hops.map((h) => h.textContent)).toEqual(['This device', 'CloudflareReported by the proxy', 'acme-vpsmuxtower'])
})

it('offers steps, never a button that closes it, for a path muxtower does not run', async () => {
  server.use(answers(CF, cloudflarePath()))
  await show(daemon('acme-vps', CF))
  fireEvent.click(await screen.findByRole('button', { name: 'How to turn it off' }))
  expect(screen.getByText('In Cloudflare, remove the public hostname that points at muxtower.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Turn public exposure off' })).toBeNull()
})

it('says which networks LAN mode serves, whichever way this device came, and the command that limits it', async () => {
  const limited = { mode: 'approved', detail: 'LAN: only approved networks.', steps: [] } as const
  server.use(answers(CF, cloudflarePath({ lan: LAN_EVERYWHERE })), answers(LAN, lanPath({ lan: { ...limited, steps: [] } })))
  await show(daemon('acme-vps', CF), daemon('desk-mini', LAN))
  verdict('acme-vps', 'public')
  verdict('desk-mini', 'unencrypted')
  expect(within(row('acme-vps')).getByText(LAN_EVERYWHERE.detail)).toBeInTheDocument()
  expect(within(row('acme-vps')).getByText('muxtower expose lan --this-network')).toBeInTheDocument()
  fireEvent.click(within(row('desk-mini')).getAllByRole('button')[0])
  expect(within(row('desk-mini')).getByText('LAN: only approved networks.')).toBeInTheDocument()
  expect(within(row('desk-mini')).queryByText('muxtower expose lan --this-network')).toBeNull()
})

it('says why a daemon has no badge: older, unreachable, not paired, removed', async () => {
  server.use(
    http.get('https://old.acme.example/v1/connection', () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 })),
    http.get('https://off.acme.example/v1/connection', () => HttpResponse.error()),
  )
  await show(
    daemon('old-box', 'https://old.acme.example'),
    daemon('spare-box', 'https://off.acme.example'),
    daemon('new-box', 'https://new.acme.example', { token: null }),
    daemon('gone-box', 'https://gone.acme.example', { rejected: true }),
  )
  verdict('old-box', 'unknown')
  fireEvent.click(within(row('old-box')).getByRole('button'))
  expect(screen.getByText('Update muxtower on old-box to see this.')).toBeInTheDocument()
  expect(await within(row('spare-box')).findByText('Unreachable')).toBeInTheDocument()
  expect(within(row('new-box')).getByText('Not paired')).toBeInTheDocument()
  expect(within(row('gone-box')).getByText('This device was removed: pair again')).toBeInTheDocument()
  for (const name of ['spare-box', 'new-box', 'gone-box']) expect(row(name).dataset.verdict).toBeUndefined()
})

const LAPTOP_TAILNET = 'https://laptop.tail0000.ts.net'
const laptop = (more: Record<string, unknown> = {}) => ({
  name: 'laptop',
  label: null,
  online: true,
  direct_url: null,
  offers: {
    items: [
      { kind: 'loopback', url: 'http://127.0.0.1:8731', reach: 'local' },
      { kind: 'tailscale', url: LAPTOP_TAILNET, reach: 'network' },
    ],
    tailscale_read: true,
  },
  ...more,
})
const nodes = (...list: unknown[]) => http.get('*/v1/nodes', () => HttpResponse.json(list))

it('puts a joined computer behind its public hub without making it public, and asks only the hub', async () => {
  const asked: string[] = []
  server.use(
    http.get('*/v1/connection', ({ request }) => {
      asked.push(new URL(request.url).origin)
      return HttpResponse.json(cloudflarePath())
    }),
    nodes(laptop()),
  )
  const direct = daemon('laptop', 'https://laptop.acme.example', { id: 'acme-vps~laptop', via: 'acme-vps', node: 'laptop' })
  await show(daemon('acme-vps', CF), direct)
  await screen.findByText('Reached via acme-vps')
  verdict('acme-vps', 'public')
  expect(row('laptop').dataset.verdict).toBeUndefined() // no badge of the hub's, and no Private for the lack of one
  expect(within(row('laptop')).queryByText(/reported by the proxy/)).toBeNull()
  fireEvent.click(within(row('laptop')).getByRole('button'))
  const hops = within(screen.getByRole('list', { name: 'Path to laptop' })).getAllByRole('listitem')
  // The proxy's word stays on the hop it is about: this device to the hub.
  expect(hops.map((h) => h.textContent)).toEqual([
    'This device',
    'CloudflareReported by the proxy',
    'acme-vpsHub',
    'laptopOver the link it opened to the hub',
  ])
  expect(within(row('laptop')).getByText(/acme-vps is public: whoever signs in there reaches the sessions on laptop/)).toBeInTheDocument()
  const ways = within(within(row('laptop')).getByRole('list', { name: 'Other ways to laptop' })).getAllByRole('listitem')
  expect(ways.map((w) => w.dataset.route)).toEqual(['loopback-http://127.0.0.1:8731', `tailscale-${LAPTOP_TAILNET}`])
  expect(within(ways[0]).queryByRole('button')).toBeNull() // on that computer itself: nothing to copy
  expect(within(ways[0]).getByText('On that computer itself')).toBeInTheDocument()
  expect(within(ways[1]).getByRole('button', { name: 'Copy: Your tailnet' })).toBeInTheDocument()
  expect(within(row('laptop')).getByText('https://laptop.acme.example')).toBeInTheDocument()
  expect(new Set(asked)).toEqual(new Set([CF]))
})

it('makes a joined computer public only by a public route of its own', async () => {
  const funnel = { kind: 'funnel', url: LAPTOP_TAILNET, reach: 'public' }
  server.use(answers(LAN, lanPath()), nodes(laptop({ offers: { items: [funnel], tailscale_read: true } })))
  await show(daemon('desk-mini', LAN))
  verdict('laptop', 'public')
  expect(within(row('laptop')).getByText('Reached via desk-mini · public by itself too')).toBeInTheDocument()
  verdict('desk-mini', 'unencrypted')
})

it('says what is not known of a joined computer, never that it has no public route', async () => {
  const unread = { items: [{ kind: 'loopback', url: 'http://127.0.0.1:8731', reach: 'local' }], tailscale_read: false }
  server.use(
    answers(LAN, lanPath()),
    nodes(laptop({ offers: null }), laptop({ name: 'studio', offers: unread, direct_url: 'https://studio.acme.example' })),
  )
  await show(daemon('desk-mini', LAN))
  await screen.findAllByText('Reached via desk-mini')
  for (const name of ['laptop', 'studio']) expect(row(name).dataset.verdict).toBeUndefined()
  fireEvent.click(within(row('laptop')).getByRole('button'))
  expect(within(row('laptop')).getByText(/Other ways to laptop: not known/)).toBeInTheDocument()
  fireEvent.click(within(row('studio')).getByRole('button'))
  expect(within(row('studio')).getByText(/Tailscale could not be read there/)).toBeInTheDocument()
  // The owner's own address for it, set on the hub, is a route too: who reaches it can't be told.
  const owner = within(row('studio')).getByText('The address set on the hub').closest('li')!
  expect(owner).toHaveTextContent('Can’t tell who reaches it')
})

it('says who reaches a listener only as far as its address tells', async () => {
  const listeners: Offers = {
    items: [
      { kind: 'network', url: null, reach: 'unknown' },
      { kind: 'network', url: 'http://203.0.113.40:8731', reach: 'unknown' },
      { kind: 'lan', url: 'http://192.168.1.20:8731', reach: 'network' },
    ],
    tailscale_read: true,
  }
  server.use(answers(LAN, lanPath({ offers: listeners })))
  await show(daemon('desk-mini', LAN))
  verdict('desk-mini', 'unencrypted')
  fireEvent.click(within(row('desk-mini')).getAllByRole('button')[0])
  const ways = within(screen.getByRole('list', { name: 'Other ways to desk-mini' })).getAllByRole('listitem')
  expect(ways.map((w) => w.textContent)).toEqual([
    'Every network it is onWhoever reaches that computer’s networks',
    'Another addressCan’t tell who reaches ithttp://203.0.113.40:8731',
    'Your network (LAN mode) · this device uses itYour networkshttp://192.168.1.20:8731',
  ])
})

it('lists every other way a daemon answers, the one this device uses marked', async () => {
  server.use(answers(TAILNET_URL, tailscalePath()))
  await show(daemon('acme-vps', TAILNET_URL))
  verdict('acme-vps', 'private')
  fireEvent.click(within(row('acme-vps')).getAllByRole('button')[0])
  const ways = within(screen.getByRole('list', { name: 'Other ways to acme-vps' })).getAllByRole('listitem')
  expect(ways.map((w) => w.textContent)).toEqual([
    'On that computer itselfOnly that computer',
    `Your tailnet · this device uses itYour tailnet’s devices${TAILNET_URL}`,
  ])
})

it('asks a joined computer itself while its hub is down', async () => {
  useFallback.setState({ down: { 'acme-vps': 1 } })
  server.use(
    http.get(`${CF}/v1/connection`, () => HttpResponse.error()),
    answers('https://laptop.acme.example', proxyPath()),
  )
  const direct = daemon('laptop', 'https://laptop.acme.example', { id: 'acme-vps~laptop', via: 'acme-vps', node: 'laptop' })
  await show(daemon('acme-vps', CF), direct)
  verdict('laptop', 'unknown')
  expect(within(row('laptop')).getByText(/direct, while acme-vps is down/)).toBeInTheDocument()
  // Now the route is this device to the computer itself, judged by its own answer.
  fireEvent.click(within(row('laptop')).getAllByRole('button')[0])
  expect(within(row('laptop')).getByText(/talks to laptop directly while acme-vps is down/)).toBeInTheDocument()
  const hops = within(screen.getByRole('list', { name: 'Path to laptop' })).getAllByRole('listitem')
  expect(hops.at(-1)).toHaveTextContent('laptopmuxtower')
})

/** acme-vps on Funnel, answering `after` once it was asked to turn it off. */
async function onFunnel(after: () => Response, status = 202) {
  let asked = false
  server.use(
    http.get(`${TAILNET_URL}/v1/connection`, () => (asked ? after() : HttpResponse.json(funnelPath()))),
    http.post(`${TAILNET_URL}/v1/connection/funnel/off`, () => {
      asked = status === 202
      return status === 202 ? new HttpResponse(null, { status }) : HttpResponse.json({ detail: 'look again' }, { status })
    }),
  )
  await show(daemon('acme-vps', TAILNET_URL))
}
async function turnOff() {
  fireEvent.click(await screen.findByRole('button', { name: 'Turn public exposure off' }))
  const dialog = await screen.findByRole('alertdialog')
  fireEvent.click(within(dialog).getByRole('button', { name: /Turn off/ }))
  return dialog
}

it('confirms with what is lost and the address to keep, then says Off once Tailscale says so', async () => {
  await onFunnel(() => HttpResponse.json(tailscalePath()))
  const dialog = await turnOff()
  expect(dialog).toHaveTextContent('This device loses acme-vps unless it is on your tailnet. So does every other device outside it.')
  expect(dialog).toHaveTextContent('this address keeps working on your tailnet')
  expect(within(dialog).getByRole('button', { name: 'Copy the tailnet address' })).toBeInTheDocument()
  expect(await screen.findByText(/^Off: the internet no longer reaches it/)).toBeInTheDocument()
  expect(row('acme-vps').dataset.verdict).toBe('private')
  expect(screen.queryByRole('alertdialog')).toBeNull()
})

it('never says Off when no answer comes after: this device may have lost the path', async () => {
  await onFunnel(() => HttpResponse.error())
  await turnOff()
  expect(await screen.findByText(/No answer: this device may have lost this path/)).toBeInTheDocument()
  expect(screen.queryByText(/^Off:/)).toBeNull()
})

it('says what went wrong, and offers it again', async () => {
  const message = 'Tailscale did not turn it off. It is still public.'
  await onFunnel(() => HttpResponse.json(funnelPath({ turn_off: { state: 'failed', error: 'still_on', message } })))
  await turnOff()
  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Turn public exposure off' })).toBeEnabled()
  expect(screen.queryByText(/^Off:/)).toBeNull()
})

it('shows a refusal in the dialog', async () => {
  await onFunnel(() => HttpResponse.error(), 409)
  const dialog = await turnOff()
  expect(await within(dialog).findByText('look again')).toBeInTheDocument()
})

it('tells of Funnel on when this device comes another way, and names who loses it', async () => {
  server.use(answers(LAN, funnelPath({ kind: 'lan', reach: 'network', steps: [] })))
  await show(daemon('acme-vps', LAN))
  expect(await screen.findByText(/the internet reaches this daemon too/)).toBeInTheDocument()
  expect(row('acme-vps').dataset.verdict).toBe('unencrypted')
  fireEvent.click(screen.getByRole('button', { name: 'Turn public exposure off' }))
  expect(await screen.findByRole('alertdialog')).toHaveTextContent('Every device outside your tailnet loses acme-vps.')
})

it('gives the steps where the daemon cannot close Funnel itself', async () => {
  server.use(answers(TAILNET_URL, funnelPath({ funnel_url: null })))
  await show(daemon('acme-vps', TAILNET_URL))
  fireEvent.click(await screen.findByRole('button', { name: 'How to turn it off' }))
  expect(screen.getByText('tailscale funnel --https=443 off')).toBeInTheDocument()
})
