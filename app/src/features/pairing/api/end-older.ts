import { pushSupport, renewSubscription } from '@/features/push/api/use-push'
import { createDaemonClient } from '@/lib/api/client'
import { noteOlder } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { loadRuntimeConfig, shippedToken } from '@/lib/runtime-config'
import { endAccess, readStanding } from './end-access'

/** Whether a pairing has a device of its own at the daemon that pairing anew leaves behind, as far as is known here. */
export const leavesOne = (before: Daemon | undefined, token: string) => !!before?.token && !before.rejected && before.token !== token

/**
 * After an address was paired again: this browser's push goes to the new pairing (`token`), then the device of the one
 * before is ended, with its own token. In that order: the daemon ends a device's push with it. Push not saved: the one
 * before stays. What is not known to have ended stays noted (`Daemon.older`, written with the new pairing, so a window
 * closed on the way leaves it too); `at` is that note's.
 */
export async function endOlder(before: Daemon, token: string, at: number) {
  const { id, url } = before
  const noted = (change: { name?: string } | null) =>
    noteOlder(id, (o) => (o.at !== at ? o : change && { ...o, ...(change.name ? { name: change.name } : {}) }))
  const saved =
    pushSupport() !== 'ok' ||
    (await renewSubscription(createDaemonClient({ url, token }), id).then(
      () => true,
      () => false,
    ))
  if (!leavesOne(before, token)) return
  const shipped = before.preset ? shippedToken(before, await loadRuntimeConfig()) : undefined
  if (shipped === before.token) return noted(null) // the site's: every visitor has it
  if (!saved || (before.preset && !shipped)) {
    const standing = await readStanding(before)
    return noted(standing.refused || standing.shared ? null : standing)
  }
  const result = await endAccess(before, { lastSeen: true, before: (name) => noted({ name }) })
  noted(result.state === 'silent' ? result : null)
}
