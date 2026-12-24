import { useRouter } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { SHOW_AFTER_MS } from './skeleton'

/** The longest it stays up for one navigation, should its end never be told. */
export const GIVE_UP_MS = 30_000

/**
 * A thin bar along the top edge while the page moved to is still loading. A route's page is a chunk of its own: the
 * address changes at once, and the router keeps the page before it, still usable, until the chunk is there (so no
 * Suspense fallback of ours ever shows). Nothing for SHOW_AFTER_MS, as every load.
 *
 * It lies over the page and takes no room, and it draws only when it comes and goes: a quick navigation costs a timer,
 * no render. Only the latest navigation counts: one replaced by another never ends for itself. A chunk that failed ends
 * too, with the error's screen.
 */
export function NavigationBar() {
  const router = useRouter()
  const [shown, setShown] = useState(false)
  useEffect(() => {
    let up = false // as `shown`: a navigation that never showed it sets no state
    let coming: ReturnType<typeof setTimeout> | undefined
    let givingUp: ReturnType<typeof setTimeout> | undefined
    const set = (next: boolean) => {
      if (up !== next) setShown((up = next))
    }
    const stop = () => {
      clearTimeout(coming)
      clearTimeout(givingUp)
    }
    const offs = [
      router.subscribe('onBeforeLoad', () => {
        stop()
        coming = setTimeout(() => set(true), SHOW_AFTER_MS)
        givingUp = setTimeout(() => set(false), GIVE_UP_MS)
      }),
      router.subscribe('onResolved', () => {
        stop()
        set(false)
      }),
    ]
    return () => {
      stop()
      offs.forEach((off) => off())
    }
  }, [router])
  return shown ? (
    <div
      role="progressbar"
      aria-label="Loading page"
      className="pointer-events-none fixed inset-x-0 top-[env(safe-area-inset-top)] z-[70] h-0.5 bg-accent motion-safe:animate-pulse"
    />
  ) : null
}
