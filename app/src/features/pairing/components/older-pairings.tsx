import { X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import { noteOlder, useDaemon } from '@/lib/daemons/store'

/** Ending it is given this long before it is spoken of (`endOlder`; mostly done within a second). */
export const OLDER_QUIET_MS = 15_000

/** Pairings of this device before the one it has, not known to have ended: said until dismissed, or until the daemon's
 *  devices, read for anything else, no longer have them (`useDevices`). */
export function OlderPairings({ daemonId }: { daemonId: string }) {
  const older = useDaemon(daemonId)?.older
  const [now, setNow] = useState(Date.now)
  const next = older?.map(({ at }) => at + OLDER_QUIET_MS).find((due) => due > now)
  useEffect(() => {
    if (next === undefined) return
    const timer = setTimeout(() => setNow(Date.now()), Math.min(next - Date.now(), OLDER_QUIET_MS)) // a clock set back
    return () => clearTimeout(timer)
  }, [next, now])
  return older
    ?.filter(({ at }) => at + OLDER_QUIET_MS <= now)
    .map(({ at, name }) => (
      <div key={at} className="flex items-start gap-2">
        <p className={`${ink.noteWarning} min-w-0 flex-1`}>
          {name ? `The older pairing “${name}”` : 'An older pairing of this device'} may still have access: revoke it under Machines ›
          Phones and browsers.
        </p>
        <Button variant="ghost" size="icon-sm" aria-label="Dismiss" onClick={() => noteOlder(daemonId, (o) => (o.at === at ? null : o))}>
          <X />
        </Button>
      </div>
    ))
}
