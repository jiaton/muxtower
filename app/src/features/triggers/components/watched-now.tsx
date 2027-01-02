import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import type { Trigger } from '@/lib/api/types'
import { useWatched } from '../api/use-triggers'

/** Whom a trigger by what sessions do means now: the few names it came with, and a tap for all of them. One that is gone is
 *  counted and named with the others, and marked. */
export function WatchedNow({ daemonId, trigger }: { daemonId: string; trigger: Trigger }) {
  const [open, setOpen] = useState(false)
  const { data: all, error, isFetching } = useWatched(daemonId, trigger.id, open)
  const { count = 0, first = [] } = trigger.watched ?? {}
  if (!count) return <>nobody</>
  const names = (all ?? first).map((s) => (s.gone ? `${s.name} · gone` : s.name)).join(', ')
  const more = all ? 0 : count - first.length
  return (
    <>
      {names}
      {more > 0 ? (
        <>
          {' '}
          <Button variant="plain" className={ink.link} disabled={isFetching} onClick={() => setOpen(true)}>
            and {more} more
          </Button>
        </>
      ) : null}
      {error ? <span className={ink.noteDanger}> {error.message}</span> : null}
    </>
  )
}
