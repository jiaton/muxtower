import { useEffect, useRef } from 'react'
import { createDaemonClient } from '@/lib/api/client'
import { useOwnDaemons, usePairedDaemons } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { dropPush, pushSupport, renewSubscription } from '../api/use-push'

const renewed = new Set<string>()

/** Once per app start and daemon: registers this browser's push subscription on the daemon again. The
 *  daemon ties it to this device (so revoking the device stops it), and a browser may have changed its
 *  subscription since. */
export function useKeepPushSubscriptions() {
  const daemons = usePairedDaemons()
  useEffect(() => {
    if (pushSupport() !== 'ok') return
    for (const daemon of daemons) {
      if (!daemon.token || daemon.rejected || daemon.via || renewed.has(daemon.id)) continue // push is the hub's
      renewed.add(daemon.id)
      void renewSubscription(createDaemonClient({ url: daemon.url, token: daemon.token }), daemon.id).catch(() => {
        renewed.delete(daemon.id) // try again on the next change
      })
    }
  }, [daemons])
}

/** A pairing that goes, in whichever window, takes this browser's push with it: the window that ended it may be closed by
 *  then. */
export function useDropForgottenPush() {
  const daemons = useOwnDaemons()
  const before = useRef<Daemon[]>([])
  useEffect(() => {
    for (const gone of before.current.filter((d) => !daemons.some(({ id }) => id === d.id)))
      void dropPush(gone.id, gone.token).catch(() => undefined) // the daemon ends it with the device too
    before.current = daemons
  }, [daemons])
}
