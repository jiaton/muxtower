import { useEffect, useState } from 'react'

/** The longest a list is taken to settle: past the retries of what it waits for, where no answer comes at all (nothing
 *  ends a request to a computer that is gone). */
export const SETTLE_MAX_MS = 10_000

/**
 * Whether the page is still at its first layout: from the start until all it is laid out by is `known` (answered, or
 * failed), at most `SETTLE_MAX_MS`. Once over it is over for the page's life: a query that failed is unknown again each
 * time it is asked anew, and a later answer (another device's change) is no first layout.
 */
export function useSettling(known: boolean): boolean {
  const [over, setOver] = useState(known)
  if (known && !over) setOver(true)
  useEffect(() => {
    if (over) return
    const timer = setTimeout(() => setOver(true), SETTLE_MAX_MS)
    return () => clearTimeout(timer)
  }, [over])
  return !over && !known
}
