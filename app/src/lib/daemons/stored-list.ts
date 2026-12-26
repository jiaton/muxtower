import type { Daemon } from './types'

/** What `muxtower.daemons` keeps, as another window of this browser may have written it. */
export interface StoredList {
  daemons: Daemon[]
  pushPrompted: boolean
  /** It holds a pairing forgotten in this window: a window that did not know wrote it back. */
  stale: boolean
}

const readable = (d: unknown): d is Daemon => {
  const { id, name, url, token } = (d ?? {}) as Record<string, unknown>
  return [id, name, url].every((v) => typeof v === 'string') && (token === null || typeof token === 'string')
}

/** Which pairing it is: paired again, it has another id. */
export const pairingKey = ({ id, token }: Daemon) => `${id} ${token}`

/**
 * The stored text as a list, whatever version wrote it; null when there is none to read, which says nothing about
 * any pairing (`known` then stays). An entry equal to a `known` one is that object, and with nothing changed the
 * list is `known` itself, so what hangs on them is left alone. A hub's computers (`via`) go with their hub.
 */
export function readStored(text: string | null, known: Daemon[], forgotten: ReadonlySet<string>): StoredList | null {
  let state: Partial<Record<'daemons' | 'pushPrompted', unknown>> | undefined
  try {
    state = (JSON.parse(text ?? 'null') as { state?: typeof state } | null)?.state
  } catch {
    return null // the text is not repeated: it may hold tokens
  }
  if (!Array.isArray(state?.daemons)) return null
  const listed = state.daemons.filter(readable)
  const kept = listed.filter((d) => !forgotten.has(pairingKey(d)))
  const daemons = kept
    .filter((d) => !d.via || kept.some((hub) => hub.id === d.via))
    .map((d) => {
      const before = known.find((k) => k.id === d.id)
      return before && JSON.stringify(before) === JSON.stringify(d) ? before : d
    })
  const same = daemons.length === known.length && daemons.every((d, i) => d === known[i])
  return { daemons: same ? known : daemons, pushPrompted: state.pushPrompted === true, stale: kept.length < listed.length }
}
