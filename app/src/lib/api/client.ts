import createClient, { type Client } from 'openapi-fetch'
import type { paths } from './schema'
import type { ConflictResponse } from './types'

export type DaemonClient = Client<paths>

export interface DaemonConnection {
  url: string
  token: string | null
}

/** The token each answer was asked with: by the time it is read the daemon may have another (`ApiError.sentToken`). */
const sentWith = new WeakMap<Response, string>()

/** One typed client per daemon. `url` is the daemon's origin (the bundled UI uses its own). */
export function createDaemonClient({ url, token }: DaemonConnection): DaemonClient {
  const client = createClient<paths>({
    baseUrl: url.replace(/\/+$/, ''),
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
  })
  if (token) client.use({ onResponse: ({ response }) => void sentWith.set(response, token) })
  return client
}

/** Present on every 401 the daemon itself sends; absent when a proxy or gate in front refused. */
export const DAEMON_AUTH_HEADER = 'x-muxtower-auth'

export class ApiError extends Error {
  readonly status: number
  /** The daemon answered (rather than something in front of it). */
  readonly fromDaemon: boolean
  readonly conflict?: ConflictResponse
  /** The token that was sent, where a daemon's client asked. */
  sentToken?: string
  /** A 429's `Retry-After`, in seconds, when the answer said (and the browser may read it). */
  readonly retryAfter?: number

  constructor(status: number, detail: unknown, fromDaemon = true, conflict?: ConflictResponse, retryAfter?: number) {
    super(typeof detail === 'string' ? detail : `request failed (${status})`)
    this.status = status
    this.fromDaemon = fromDaemon
    this.conflict = conflict
    this.retryAfter = retryAfter
  }

  /** The daemon rejected this device's token: it was revoked. */
  get tokenRejected() {
    return this.status === 401 && this.fromDaemon
  }

  /** The daemon has no such address: it is from before it (its own words, which nothing in front of it that finds no daemon
   *  just now says). */
  get noSuchAddress() {
    return this.status === 404 && this.message === 'Not Found'
  }

  /** A proxy or sign-in gate in front of the daemon refused the request. */
  get blockedByGate() {
    return (this.status === 401 || this.status === 403) && !this.fromDaemon
  }
}

/** Refused because the agent's input box cannot be seen, so what it holds is not known: nothing was typed, and the
 *  owner may send it all the same (`box_unseen_ok`). */
export const isBoxUnseen = (error: unknown) => error instanceof ApiError && error.conflict?.code === 'input_box_not_known'

/** An answer refused because the request it named is not the one waiting (any more): nothing was pressed. A daemon from
 *  before 0.1.425 says so of some requests, in its words alone. */
export const isRequestChanged = (error: unknown) =>
  error instanceof ApiError &&
  error.status === 409 &&
  (error.conflict?.code === 'request_changed' || error.message === 'already answered where it runs')

export function responseKind(res: Response): 'ok' | 'rejected' | 'blocked' | 'error' {
  if (res.ok) return 'ok'
  if (res.status === 401 && res.headers.has(DAEMON_AUTH_HEADER)) return 'rejected'
  if (res.status === 401 || res.status === 403) return 'blocked'
  return 'error'
}

/** Unwraps an openapi-fetch result so TanStack Query sees a thrown error on non-2xx. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (!result.response.ok) {
    const kind = responseKind(result.response)
    const detail =
      kind === 'blocked'
        ? 'A sign-in page in front of this daemon refused the request.'
        : (result.error as { detail?: unknown } | undefined)?.detail
    const conflict = result.response.status === 409 && typeof detail === 'string' ? (result.error as ConflictResponse) : undefined
    const wait = Number(result.response.headers.get('Retry-After') ?? NaN)
    const retryAfter = Number.isFinite(wait) && wait >= 0 ? wait : undefined
    const error = new ApiError(result.response.status, detail, kind !== 'blocked', conflict, retryAfter)
    error.sentToken = sentWith.get(result.response)
    throw error
  }
  return result.data as T
}

/** For 204 responses: throws on error, returns nothing. */
export function check(result: { error?: unknown; response: Response }): void {
  unwrap({ ...result, data: undefined })
}
