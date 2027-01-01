import { ApiError, check, createDaemonClient, unwrap, type DaemonConnection } from '@/lib/api/client'

/** The whole of it, asking first and looking after: then the owner is told that it is not known. */
export const END_ACCESS_MS = 8_000
const LOOK_MS = 2_000 // what is only said (the last device), and the look after an end with no answer
const DIRECT = 'direct:' // a key of a hub's device (`nodes/direct_keys.py`): nobody who could allow another
const SHARED = 'shared' // the name of the token every device has alike (`builders.py`)

const within = (ms: number) => {
  const controller = new AbortController()
  setTimeout(() => controller.abort(), ms)
  return controller.signal
}
const isRefused = (error: unknown) => error instanceof ApiError && error.tokenRejected

/** What the daemon says of this device's own token. */
export interface Standing {
  /** This device's name there; not known without an answer. */
  name?: string
  /** The daemon refuses the token (the daemon itself, not a sign-in page in front of it). */
  refused: boolean
  /** The token is the one every device has: none of this device's own to end. */
  shared: boolean
  /** No other device is listed, where a new one needs one to allow it: in no hub, or with computers of its own
   *  (`auth/routes.py` `waits`). Not when any of it could not be read. */
  last: boolean
}

export async function readStanding(daemon: DaemonConnection, ms = END_ACCESS_MS - LOOK_MS): Promise<Standing> {
  const client = createDaemonClient(daemon)
  const signal = within(Math.min(ms, LOOK_MS))
  const known = <T>(answer: Promise<T>) => answer.catch(() => undefined)
  const [me, devices, hub, nodes] = await Promise.all([
    client
      .GET('/v1/me', { signal: within(ms) })
      .then(unwrap)
      .catch((error: unknown) => ({ token_name: undefined, refused: isRefused(error) })),
    known(client.GET('/v1/devices', { signal }).then(unwrap)),
    known(client.GET('/v1/hub', { signal }).then(unwrap)),
    known(client.GET('/v1/nodes', { signal }).then(unwrap)),
  ])
  const listed = devices?.some((d) => d.current)
  const counts = hub && nodes && (!hub.url || nodes.length > 0)
  return {
    name: me.token_name,
    refused: 'refused' in me && me.refused,
    shared: me.token_name === SHARED && listed === false,
    last: Boolean(listed && counts && !devices!.some((d) => !d.current && !d.name.startsWith(DIRECT))),
  }
}

/** `silent`: not known, so it may still have access. `last`, `shared`: nothing was ended, the owner is told first. */
export type EndedAccess = { state: 'ended' | 'shared' } | { state: 'last' | 'silent'; name?: string }

/**
 * Ends this device's own access to a daemon, with its own token: `DELETE /v1/devices/{its name}`, which a device may
 * do for itself, and which ends its keys on the hub's computers too. The daemon ends the token before it tells them, so
 * with a slow one there is no answer in time though it is done: its own refusal of the token then says so.
 * `lastSeen`: the owner was told that it is the last device. `before`: called just before the end is asked for, with this device's name.
 */
export async function endAccess(
  daemon: DaemonConnection,
  { lastSeen = false, before }: { lastSeen?: boolean; before?: (name: string) => void } = {},
): Promise<EndedAccess> {
  const until = Date.now() + END_ACCESS_MS
  const { name, refused, shared, last } = await readStanding(daemon)
  if (refused) return { state: 'ended' }
  if (!name) return { state: 'silent', name }
  if (shared) return { state: 'shared' }
  if (last && !lastSeen) return { state: 'last', name }
  before?.(name)
  const client = createDaemonClient(daemon)
  try {
    const signal = within(until - LOOK_MS - Date.now())
    check(await client.DELETE('/v1/devices/{name}', { params: { path: { name } }, signal }))
    return { state: 'ended' }
  } catch (error) {
    if (isRefused(error)) return { state: 'ended' }
    if (error instanceof ApiError && error.status === 404 && error.message.startsWith('no device named'))
      return { state: name === SHARED ? 'shared' : 'ended' }
  }
  const gone = await client
    .GET('/v1/me', { signal: within(until - Date.now()) })
    .then(unwrap)
    .then(() => false, isRefused)
  return gone ? { state: 'ended' } : { state: 'silent', name }
}
