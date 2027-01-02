import { useNavigate, useRouter } from '@tanstack/react-router'
import { useEffect } from 'react'
import { LAYER_MARK, openLayers } from '@/components/ui/back-stack'
import { onConciergeRestarted } from '../api/use-restart-concierge'

/** No overlay is open, and the last one's history entry is gone: the entry on top is the page's own. */
const atPage = () => openLayers() === 0 && !(window.history.state as Record<string, unknown> | null)?.[LAYER_MARK]

/** The Concierge restarted while this page shows it: the page goes on with the new one, in place of the old in the history,
 *  so that Back does not lead to the archived one; to the list, where the new one is not known here yet. Only once the
 *  question (and a drawer it was asked in) has closed: until then the entry on top is theirs, and replacing that one would
 *  leave the page under it. Left meanwhile, the page goes nowhere. */
export function useFollowRestart(daemonId: string, sessionId: string) {
  const navigate = useNavigate()
  const { history } = useRouter()
  useEffect(() => {
    let go: (() => void) | null = null
    let timer: ReturnType<typeof setTimeout> | undefined
    const look = () => {
      clearTimeout(timer)
      // After every listener of this step of the history: the overlays' own among them.
      timer = setTimeout(() => {
        if (!go || !atPage()) return
        const now = go
        go = null
        now()
      })
    }
    const unheard = onConciergeRestarted((r) => {
      if (r.daemonId !== daemonId || r.from !== sessionId) return
      go = () =>
        void (r.listed
          ? navigate({ to: '/d/$daemonId/s/$sessionId', params: { daemonId, sessionId: r.to }, search: true, replace: true })
          : navigate({ to: '/', search: true, replace: true }))
      look()
    })
    const unsubscribe = history.subscribe(look)
    return () => {
      clearTimeout(timer)
      unheard()
      unsubscribe()
    }
  }, [daemonId, sessionId, navigate, history])
}
