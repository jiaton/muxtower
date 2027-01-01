import { Navigate, createFileRoute, useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Pane, PaneBody, PaneHeader } from '@/components/ui/pane'
import { look } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'
import { useAllTriggers } from '@/features/triggers/api/use-triggers'
import { NewTriggerDialog } from '@/features/triggers/components/trigger-dialog'
import { OpenedTrigger, TriggerList, type OpenTrigger } from '@/features/triggers/components/trigger-list'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'

export const Route = createFileRoute('/_sessions/triggers')({ component: TriggersPage })

/** Triggers: what happens without the owner. Beside the session list where a session would open (from `md`); on a phone
 *  a sheet over the list. What is open over it is kept here, above both, so a phone unfolded keeps it. */
function TriggersPage() {
  const phone = !useMediaQuery(SPLIT_QUERY)
  const navigate = useNavigate()
  const { shown, known, hubs, entries } = useAllTriggers()
  const [open, setOpen] = useState<OpenTrigger | null>(null)
  const [making, setMaking] = useState(false)
  // No hub has timers: its triggers are in its settings, as before this page.
  if (known && !shown && hubs.length)
    return <Navigate to="/settings/$category/$page" params={{ category: 'teams', page: 'triggers' }} replace />
  const maker = hubs.find((h) => h.timers)?.daemon

  const list = (
    <>
      {hubs
        .filter((h) => h.error)
        .map((h) => (
          <Banner key={h.daemon.id} tone="error" className="mx-4 mb-3">
            {h.daemon.name}: {h.error!.message}
          </Banner>
        ))}
      {!entries.length && (!known || hubs.some((h) => h.isPending)) ? (
        <Loading />
      ) : (
        <TriggerList entries={entries} hubs={hubs.length} onOpen={setOpen} />
      )}
    </>
  )
  const add = (
    <Button variant="outline" size="sm" disabled={!maker} onClick={() => setMaking(true)}>
      <Plus /> New
    </Button>
  )
  return (
    <>
      {phone ? (
        <Dialog open onOpenChange={(o) => o || void navigate({ to: '/' })}>
          <DialogContent title="Triggers" fill back={false} actions={add}>
            <div className={look.rule.top}>{list}</div>
          </DialogContent>
        </Dialog>
      ) : (
        <Pane className="flex-1" aria-label="Triggers" data-component="triggers">
          <PaneHeader title={<h1>Triggers</h1>} actions={add} />
          <PaneBody>
            <div className="mx-auto w-full max-w-3xl">{list}</div>
          </PaneBody>
        </Pane>
      )}
      <OpenedTrigger entries={entries} open={open} onChange={setOpen} />
      {making && maker ? <NewTriggerDialog daemonId={maker.id} onClose={() => setMaking(false)} /> : null}
    </>
  )
}
