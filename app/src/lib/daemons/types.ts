export type StreamAuth = 'cookie' | 'subprotocol' | 'query'

export interface OlderPairing {
  at: number
  name?: string
}

export interface Daemon {
  id: string
  name: string
  /** Follow server renames for automatic labels. Undefined on older saved devices. */
  followName?: boolean
  url: string
  /** Null until the daemon has been paired (e.g. the bundled daemon before pairing). */
  token: string | null
  /** Came from the deployment's /config.json, not added on this device. */
  preset?: boolean
  /** The WebSocket auth method that last worked for this daemon. */
  streamAuth?: StreamAuth
  /** The daemon answered 401 to this token (revoked): stop polling and reconnecting until re-paired. */
  rejected?: boolean
  /** This device is ending its access there (Forget): of which token, and since when (`ENDING_MS`). */
  ending?: { token: string; at: number }
  /** Pairings of this device here before the one it has, not known to have ended (`features/pairing/api/end-older.ts`):
   *  since when, and the device's name there once known. Never a token. */
  older?: OlderPairing[]
  /** This browser's push subscription on the daemon, if notifications are on. */
  pushSubscriptionId?: string
  /** Push also says when an agent finishes a turn (default on). */
  pushDone?: boolean
  /** A computer joined to the hub with this id, reached directly only while that hub does not answer: its
   *  address and a token of its own came from the hub (`lib/daemons/fallback.ts`). */
  via?: string
  /** Its name on that hub. */
  node?: string
}
