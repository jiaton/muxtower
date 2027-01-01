import { Navigate, createFileRoute, useNavigate } from '@tanstack/react-router'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { Pane, PaneBody, PaneHeader } from '@/components/ui/pane'
import { look } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'
import { useAllTriggers } from '@/features/triggers/api/session-index'
import { useTimers } from '@/features/triggers/api/use-triggers'
import { TriggerEditor } from '@/features/triggers/components/trigger-editor'
import { OpenedTrigger, TriggerList, type OpenTrigger } from '@/features/triggers/components/trigger-list'
import { START_MODE_SETTING } from '@/features/triggers/components/triggers-settings'
import { examplesFor, type Example } from '@/features/triggers/model/examples'
import type { Daemon } from '@/lib/daemons/types'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'

export const Route = createFileRoute('/_sessions/triggers')({ component: TriggersPage })

/** Triggers: what happens without the owner. Beside the session list where a session would open (from `md`); on a phone
 *  a sheet over the list. What is open over it is kept here, above both, so a phone unfolded keeps it. */
function TriggersPage() {
  const phone = !useMediaQuery(SPLIT_QUERY)
  const navigate = useNavigate()
  const { shown, known, hubs, entries } = useAllTriggers()
  const [open, setOpen] = useState<OpenTrigger | null>(null)
  // The hubs a new one can be made on, as they were when its form opened, and the example it began with.
  const [making, setMaking] = useState<{ hubs: Daemon[]; example?: Example } | null>(null)
  // The hub a new one is made on first (`makers`), by what its timers can do.
  const examples = examplesFor(useTimers(hubs.find((h) => h.timers && !h.error)?.daemon.id ?? '').data)
  // No hub has timers: its triggers are in its settings, as before this page. One that did not answer says nothing of that:
  // while none has, this page stays and says why.
  const unheard = hubs.length > 0 && hubs.every((h) => h.error)
  if (known && !shown && !unheard)
    return <Navigate to="/settings/$category/$page" params={{ category: 'teams', page: 'triggers' }} replace />
  // A hub with timers first: one from before them makes only those from outside.
  const makers = [...hubs]
    .filter((h) => !h.error)
    .sort((a, b) => Number(b.timers) - Number(a.timers))
    .map((h) => h.daemon)
  // The first hub's start mode is on the settings' own page, another's on that hub's.
  const showSetting = (id: string) => {
    const hub = hubs.find((h) => h.daemon.id === id)?.daemon
    if (!hub || hub.id === hubs[0]?.daemon.id)
      return void navigate({ to: '/settings/$category', params: { category: 'teams' }, search: { focus: 'triggers.start_mode' } })
    const params = { daemonId: hub.id, machine: hub.name }
    void navigate({ to: '/settings/machines/$daemonId/$machine', params, hash: START_MODE_SETTING })
  }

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
      ) : !entries.length && unheard ? null : (
        <TriggerList
          entries={entries}
          hubs={hubs.length}
          examples={examples}
          onExample={(example) => setMaking({ hubs: makers, example })}
          onOpen={setOpen}
        />
      )}
    </>
  )
  const add = (
    <Button variant="outline" size="sm" disabled={!shown} onClick={() => setMaking({ hubs: makers })}>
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
      <OpenedTrigger entries={entries} open={open} onChange={setOpen} onShowSetting={showSetting} />
      {making?.hubs.length ? <TriggerEditor {...making} onClose={() => setMaking(null)} onShowSetting={showSetting} /> : null}
    </>
  )
}
