import { useEffect, useState } from 'react'

/** The time, read again every `ms`: countdowns stay live. */
export function useNow(ms = 15_000) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    // Put away meanwhile (`DrawerContent`), it missed its steps. Only then: no second draw of each row as a list comes.
    setNow((was) => (Date.now() - was >= ms ? Date.now() : was))
    const id = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(id)
  }, [ms])
  return now
}
