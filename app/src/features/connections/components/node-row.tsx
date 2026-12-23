import { useState } from 'react'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink } from '@/components/ui/intents'
import type { Offers } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { useConnection } from '../api/use-connection'
import { judge } from '../model/judge'
import { ownPublic } from '../model/routes'
import { hops } from '../model/words'
import { PathDrawn } from './path-hops'
import { RoutesList } from './routes-list'
import { RowShell } from './row-shell'

/** A computer joined to a hub: it opened a link to the hub, and this device reaches it through the hub. The route
 *  drawn is the hub's path and one hop more; the hub's badge stays on the hub's row. Public here only for a public
 *  route of its own (Funnel, as its Tailscale said); never Private for the lack of one. `offers`: its own routes,
 *  as it told the hub (null: not known). `ownerUrl`: the address the owner set for it on the hub. `direct`: its
 *  address for while the hub is down. */
export function NodeRow({
  hub,
  name,
  online,
  offers,
  ownerUrl,
  direct,
}: {
  hub: Daemon
  name: string
  online: boolean
  offers?: Offers | null
  ownerUrl?: string | null
  direct?: string
}) {
  const query = useConnection(hub)
  const [open, setOpen] = useState(false)
  const own = ownPublic(offers)
  const sub = `Reached via ${hub.name}${own ? ' · public by itself too' : ''}${online ? '' : ' · offline'}`
  const judged = query.data !== undefined && !query.error ? judge(hub.url, query.data) : null
  return (
    <RowShell name={name} sub={sub} verdict={own ? 'public' : undefined} open={open} onOpenChange={setOpen}>
      <div className="flex min-w-0 flex-col gap-3">
        {judged ? (
          <PathDrawn hops={hops(judged, hub.name, name)} label={`Path to ${name}`} />
        ) : (
          <p className={ink.body}>Through {hub.name}, whose path is not known yet.</p>
        )}
        {judged?.verdict === 'public' ? (
          <p className={ink.body}>
            {hub.name} is public: whoever signs in there reaches the sessions on {name} too. See {hub.name} above.
          </p>
        ) : null}
        <RoutesList name={name} offers={online ? offers : null} ownerUrl={ownerUrl} />
        {direct ? (
          <DetailList>
            <DetailItem label="If the hub is down" code copy={direct} copyLabel={`Copy the address of ${name}`}>
              {direct}
            </DetailItem>
          </DetailList>
        ) : null}
      </div>
    </RowShell>
  )
}
