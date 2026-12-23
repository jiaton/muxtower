import type { Offer, Offers } from '@/lib/api/types'

/** One way a computer answers, as a row of "Other ways" shows it: never the path this device takes, which the hops
 *  draw. `copy`: an address to copy; none for one only that computer reaches, or one with no single address. */
export interface Route {
  key: string
  title: string
  sub: string
  url: string | null
  copy: string | null
  public: boolean
  /** The address this device uses for it. */
  inUse: boolean
}

/** What each kind is called. A kind this app does not know (a newer daemon) is "Another way". */
const TITLE: Record<Offer['kind'], string> = {
  loopback: 'On that computer itself',
  network: 'Another address',
  lan: 'Your network (LAN mode)',
  tailscale: 'Your tailnet',
  funnel: 'Tailscale Funnel',
  public_url: 'Its public_url',
}

const REACH: Record<Offer['reach'], string> = {
  local: 'Only that computer',
  network: 'Your networks',
  public: 'Anyone on the internet',
  unknown: 'Can’t tell who reaches it',
}

const origin = (url: string) => {
  try {
    return new URL(url).origin
  } catch {
    return url
  }
}

/** Its offers as rows, then the owner's own address for it (`direct_url`, set on the hub), when that is another one.
 *  `using`: the address this device uses, marked. */
export function routesOf(offers: Offers, { using, ownerUrl }: { using?: string; ownerUrl?: string | null } = {}): Route[] {
  const rows = offers.items.map((o, i): Route => {
    const everywhere = o.kind === 'network' && o.url === null
    return {
      key: `${o.kind}-${o.url ?? i}`,
      title: everywhere ? 'Every network it is on' : (TITLE[o.kind] ?? 'Another way'),
      sub: everywhere
        ? 'Whoever reaches that computer’s networks'
        : o.kind === 'tailscale'
          ? 'Your tailnet’s devices'
          : (REACH[o.reach] ?? REACH.unknown),
      url: o.kind === 'loopback' ? null : o.url,
      copy: o.kind === 'loopback' ? null : o.url,
      public: o.reach === 'public',
      inUse: !!using && !!o.url && origin(o.url) === origin(using),
    }
  })
  if (ownerUrl && !rows.some((r) => r.url && origin(r.url) === origin(ownerUrl)))
    rows.push({
      key: 'owner',
      title: 'The address set on the hub',
      sub: REACH.unknown,
      url: ownerUrl,
      copy: ownerUrl,
      public: false,
      inUse: !!using && origin(ownerUrl) === origin(using),
    })
  return rows
}

/** A route of its own that the internet reaches, as Tailscale said: only then is a computer Public by itself. */
export const ownPublic = (offers: Offers | null | undefined) => offers?.items.some((o) => o.reach === 'public') ?? false
