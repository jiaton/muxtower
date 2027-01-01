import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'
import { useShallow } from 'zustand/react/shallow'
import { forgetAttachments } from '../attachment-drafts'
import { randomId } from '@/lib/id'
import { isActive, useFallback, withDirect, type DirectNode } from './fallback'
import type { Daemon, OlderPairing } from './types'
import { mergeWithDefaults } from '../persist-merge'
import { onResume } from '../resume'
import { pairingKey, readStored } from './stored-list'

interface DaemonsState {
  daemons: Daemon[]
  add: (daemon: Omit<Daemon, 'id'>) => Daemon
  update: (id: string, patch: Partial<Omit<Daemon, 'id'>>) => void
  remove: (id: string) => void
  /** The computers joined to hub `hubId` as the hub handed them over, to reach directly while it is down. */
  setDirect: (hubId: string, found: DirectNode[]) => void
  /** This browser was asked once to get notified (`FirstVisitPrompt`): either answer, and never again. */
  pushPrompted: boolean
  setPushPrompted: () => void
}

export const normalizeUrl = (url: string) => url.trim().replace(/\/+$/, '')

const KEY = 'muxtower.daemons'
/** The pairings the owner forgot in this window: one written back by a window that did not know is dropped again. */
const forgotten = new Set<string>()
/** How long a pairing added or changed here is written once more if another window's write lacks it. Two windows that
 *  write at the same moment both start from the same list, so the later write drops the earlier change, and each
 *  hears of the other's within milliseconds; 2 s leaves room for a busy machine, and is too short for the owner to have
 *  forgotten it in the other window meanwhile. After it, what is stored counts. */
const AGAIN_MS = 2_000
/** Changes made here lately, each written again at most once (so the windows cannot answer each other for ever). */
let recent: { id: string; at: number; again: (daemons: Daemon[]) => Daemon[] }[] = []
const isRecent = ({ at }: { at: number }) => Math.abs(Date.now() - at) < AGAIN_MS // no timer: those of a hidden window are late
let unsaved = false // the last write failed: this window's list is ahead of what is stored
let taking = false // taking over what is stored: nothing to write

const local = createJSONStorage<DaemonsState>(() => localStorage)
const storage: typeof local = local && {
  ...local,
  setItem: (name, value) => {
    if (taking) return
    unsaved = true
    void local.setItem(name, value)
    unsaved = false
  },
}

// Every window of this browser keeps the same list, and writes it whole: each change starts from what is stored now
// (`takeStored`), never from what this window last knew, which may be older than another one's change.
export const useDaemonsStore = create<DaemonsState>()(
  persist(
    (write, get) => {
      const set: typeof write = (change: Parameters<typeof write>[0]) => {
        takeStored()
        write(change)
      }
      /** A change of pairing `id`; `again` makes it once more where a write made at the same moment dropped it, and
       *  leaves a list that has it as it is. */
      const make = (id: string, change: (daemons: Daemon[]) => Daemon[], again = change) => {
        set((s) => ({ daemons: change(s.daemons) }))
        recent = [...recent.filter(isRecent), { id, at: Date.now(), again }]
      }
      return {
        daemons: [],
        pushPrompted: false,
        setPushPrompted: () => set({ pushPrompted: true }),
        add: (input) => {
          const url = normalizeUrl(input.url)
          takeStored()
          const merge = (existing: Daemon) => {
            const merged = { ...existing, ...input, url, token: input.token ?? existing.token }
            if (input.token) {
              merged.rejected = false // a fresh token from pairing
              delete merged.ending
            }
            return merged
          }
          const at = (daemons: Daemon[]) => daemons.find((d) => d.url === url)
          const existing = at(get().daemons)
          const made = existing ? merge(existing) : { ...input, url, id: randomId() }
          const change = (daemons: Daemon[]) => {
            const there = at(daemons)
            return there ? daemons.map((d) => (d === there ? merge(d) : d)) : [...daemons, made]
          }
          make(made.id, change, (daemons) => {
            const there = at(daemons)
            return there && (made.token === null || there.token === made.token) ? daemons : change(daemons)
          })
          return made
        },
        update: (id, patch) => {
          const change = (daemons: Daemon[]) =>
            daemons.map((d) => (d.id === id ? { ...d, ...patch, url: patch.url ? normalizeUrl(patch.url) : d.url } : d))
          // What is said of a token is not said again: the pairing may have another by then.
          if ('rejected' in patch || 'ending' in patch || 'older' in patch) set((s) => ({ daemons: change(s.daemons) }))
          else make(id, change)
        },
        remove: (id) => {
          takeStored()
          const gone = get().daemons.find((d) => d.id === id)
          if (gone?.token && !gone.via) forgotten.add(pairingKey(gone))
          recent = recent.filter((c) => c.id !== id)
          set((s) => ({ daemons: s.daemons.filter((d) => d.id !== id && d.via !== id) }))
        },
        setDirect: (hubId, found) =>
          set((s) => {
            const hub = s.daemons.find((d) => d.id === hubId)
            return hub ? { daemons: withDirect(s.daemons, hub, found) } : s
          }),
      }
    },
    { name: KEY, version: 1, storage, merge: mergeWithDefaults },
  ),
)

/** Takes over what another window stored, writing nothing. Whether that has to be written again: it still holds a
 *  pairing forgotten here. The demo has a list of its own at each visit. */
function takeStored(): boolean {
  if (unsaved || import.meta.env.MODE === 'demo') return false
  let text: string | null
  try {
    text = localStorage.getItem(KEY)
  } catch {
    return false // refused: this window goes on by itself
  }
  const { daemons, pushPrompted } = useDaemonsStore.getState()
  const stored = readStored(text, daemons, forgotten)
  if (!stored) return false
  if (stored.daemons !== daemons || stored.pushPrompted !== pushPrompted) {
    taking = true
    try {
      useDaemonsStore.setState({ daemons: stored.daemons, pushPrompted: stored.pushPrompted })
    } finally {
      taking = false
    }
  }
  return stored.stale
}

// Upload ids belong to a pairing. A hub can be paired again with the same id, and forgetting
// one also removes its direct nodes. Merely switching to or from a fallback keeps both drafts.
useDaemonsStore.subscribe(({ daemons }, previous) => {
  if (daemons === previous.daemons) return
  const changed = new Set<string>()
  for (const old of previous.daemons) {
    const next = daemons.find((d) => d.id === old.id)
    if (!next?.token || next.rejected || next.url !== old.url || next.token !== old.token) changed.add(old.id)
  }
  for (const { id, via } of previous.daemons) {
    if (changed.has(id) || (via && changed.has(via))) forgetAttachments((key) => key.startsWith(id + '/'))
  }
})

takeStored() // at the start too: a list another version wrote
const heard = () => {
  const stale = takeStored()
  const { daemons } = useDaemonsStore.getState()
  let next = daemons
  recent = recent.filter(isRecent).filter(({ again }) => {
    const after = again(next)
    if (JSON.stringify(after) === JSON.stringify(next)) return true
    next = after
    return false // once
  })
  if (stale || next !== daemons) useDaemonsStore.setState({ daemons: next })
}
// Not for a storage cleared by the browser (no key): no pairing was forgotten.
if (typeof window !== 'undefined') window.addEventListener('storage', (e) => e.key === KEY && heard())
onResume(heard) // a frozen page is told of nothing meanwhile

/** Daemons this device talks to now: paired, the token not rejected, and a hub's node (`via`) only while
 *  its hub is down (`fallback.ts`). */
export function usePairedDaemons() {
  const down = useFallback((f) => f.down)
  return useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.token !== null && !d.rejected && isActive(d, down))))
}

/** The daemons this device paired with itself: not the hub's nodes it reaches only while their hub is down. */
export const useOwnDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => !d.via)))
export const useRejectedDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.rejected && !d.via)))

/** Called when a daemon answers 401: its token was revoked, so further requests would only be counted as
 *  failed logins by the daemon's proxy (fail2ban). */
export function markRejected(id: string, token = find(id)?.token) {
  takeStored()
  const daemon = find(id)
  // Paired again meanwhile, in another window: that token was not the one refused.
  if (!daemon || daemon.token !== token) return
  // Refused as its access was being ended: that is done, so the pairing goes, in whichever window hears it.
  if (isEnding(daemon)) finishForget(id, daemon.token)
  else if (!daemon.rejected) useDaemonsStore.getState().update(id, { rejected: true })
}

/** How long a refusal of a token counts as the end asked for here: longer than the asking (`END_ACCESS_MS`), and short,
 *  as a window closed meanwhile leaves the mark behind; after it a refusal is shown as one. */
export const ENDING_MS = 15_000
const isEnding = ({ ending, token }: Daemon) => ending?.token === token && Math.abs(Date.now() - ending!.at) < ENDING_MS

/** This device asks the daemon to end `token` now (again: its time starts anew). */
export function startEnding(id: string, token: string) {
  takeStored()
  if (find(id)?.token === token) useDaemonsStore.getState().update(id, { ending: { token, at: Date.now() } })
}

/** The owner keeps the pairing after all: a refusal is shown as one. */
export function stopEnding(id: string) {
  takeStored()
  if (find(id)?.ending) useDaemonsStore.getState().update(id, { ending: undefined })
}

/** Drops the pairing that has `token`: not one made anew meanwhile, which has its id. */
export function finishForget(id: string, token: string | null) {
  takeStored()
  if (find(id)?.token === token) useDaemonsStore.getState().remove(id)
}

/** This device's own pairing with an address, as stored now. */
export function pairingAt(url: string) {
  takeStored()
  return useDaemonsStore.getState().daemons.find((d) => d.url === normalizeUrl(url) && !d.via)
}

/** Changes what is noted of pairings before (`Daemon.older`): `change` gives each as it is now, or null once it is over. */
export function noteOlder(id: string, change: (older: OlderPairing) => OlderPairing | null) {
  takeStored()
  const before = find(id)?.older
  if (!before) return
  const older = before.map(change).filter((o) => o !== null)
  if (older.length === before.length && older.every((o, i) => o === before[i])) return
  useDaemonsStore.getState().update(id, { older: older.length ? older : undefined })
}
const find = (id: string) => useDaemonsStore.getState().daemons.find((d) => d.id === id)
export const useUnpairedDaemons = () => useDaemonsStore(useShallow((s) => s.daemons.filter((d) => d.token === null)))
export const useDaemon = (id: string) => useDaemonsStore((s) => s.daemons.find((d) => d.id === id))
