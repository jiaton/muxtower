import { Power } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { SettingRow } from '@/components/ui/setting-row'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { isAssistant } from '@/features/sessions/model/facets'
import { useTimers, useTriggers } from '@/features/triggers/api/use-triggers'
import { afterConcierge } from '@/features/triggers/model/concierge-timers'
import { hasPlaces } from '@/features/triggers/model/places'
import type { SettingView } from '@/lib/api/types'
import { useControlSize } from '@/lib/use-control-size'
import { useRestartConcierge } from '../api/use-restart-concierge'
import type { Changer } from '../components/group-view'

export const CONCIERGE_KEY = 'concierge.enabled'

/**
 * The concierge's switch (`children`, given how to change it), and Restart under it while it runs. Switched off where it
 * has set timers, it asks first and says what becomes of them; without any, or where they cannot be counted (an older
 * hub, a list not read yet), it is switched off at once.
 */
export function ConciergeRow({
  daemonId,
  view,
  change,
  children,
}: {
  daemonId: string
  view: SettingView
  change: Changer
  children: (change: Changer) => ReactNode
}) {
  const size = useControlSize()
  const places = hasPlaces(useTimers(daemonId).data)
  const triggers = useTriggers(daemonId).data
  const { entries, loading } = useSessionEntries()
  const session = entries.find((e) => e.daemon.id === daemonId && isAssistant(e.session) && !e.session.archived_at)?.session
  const restart = useRestartConcierge(daemonId)
  // What is asked: to restart this very one, as the owner saw it then (another device may have put a new one in its place
  // meanwhile: the hub refuses then, and that one works on); or to set it to this value (false, or null: back to the
  // default, which is off).
  const [asking, setAsking] = useState<{ restart: string } | { value: unknown } | null>(null)
  const isOn = view.value === true
  const after = places && triggers && !loading ? afterConcierge(triggers, session?.id ?? null) : ''
  const close = () => setAsking(null)

  const asked: Changer = {
    ...change,
    set: (key, value) => (isOn && value !== true && after ? setAsking({ value }) : change.set(key, value)),
  }
  return (
    <>
      {children(asked)}
      {isOn && places && session ? (
        <SettingRow
          id="concierge.restart"
          label="Restart"
          help="A new conversation; its timers and the sessions it watches are kept."
          size={size}
        >
          <Button variant="outline" size={size} onClick={() => setAsking({ restart: session.id })}>
            Restart
          </Button>
        </SettingRow>
      ) : null}
      {asking && 'restart' in asking ? (
        <ConfirmDialog
          weight="ending"
          title="Restart the Concierge?"
          description="A new conversation starts; the old one stays under Archived. Its timers and the sessions it watches are kept. What it is working on now is cut off."
          action={<>Restart</>}
          progress={restart}
          onConfirm={() => restart.mutate(asking.restart, { onSuccess: close })}
          onCancel={close}
        />
      ) : asking ? (
        <ConfirmDialog
          weight="ending"
          title="Turn the Concierge off?"
          description={after}
          action={
            <>
              <Power /> Turn off
            </>
          }
          onConfirm={() => {
            change.set(CONCIERGE_KEY, asking.value)
            close()
          }}
          onCancel={close}
        />
      ) : null}
    </>
  )
}
