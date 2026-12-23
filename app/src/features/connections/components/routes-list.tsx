import { CopyButton } from '@/components/ui/copy-button'
import { ink, look } from '@/components/ui/intents'
import type { Offers } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { routesOf } from '../model/routes'

/** Every other way a computer answers, drawn as alternatives (dashed, quiet) under the path this device takes. `offers`
 *  null: not known (an older muxtower there, or it is offline), never "none". */
export function RoutesList({
  name,
  offers,
  using,
  ownerUrl,
}: {
  name: string
  offers: Offers | null | undefined
  using?: string
  ownerUrl?: string | null
}) {
  if (!offers) return <p className={ink.body}>Other ways to {name}: not known. It runs an older muxtower, or it is offline.</p>
  const routes = routesOf(offers, { using, ownerUrl })
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p className={ink.label}>Other ways it answers</p>
      {routes.length ? (
        <ul aria-label={`Other ways to ${name}`} className="flex min-w-0 flex-col gap-1.5">
          {routes.map((r) => (
            <li key={r.key} data-route={r.key} className={cn(look.alternative, 'flex min-w-0 items-center gap-2 px-3 py-1.5')}>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className={ink.normal}>
                  {r.title}
                  {r.inUse ? <span className={ink.meta}> · this device uses it</span> : null}
                </span>
                <span className={r.public ? ink.noteDanger : ink.meta}>{r.sub}</span>
                {r.url ? <span className={cn(ink.codeMeta, 'break-all')}>{r.url}</span> : null}
              </span>
              {r.copy ? <CopyButton text={r.copy} label={`Copy: ${r.title}`} /> : null}
            </li>
          ))}
        </ul>
      ) : (
        <p className={ink.meta}>None it could name.</p>
      )}
      {offers.tailscale_read ? null : (
        <p className={ink.meta}>Tailscale could not be read there: a tailnet or Funnel route may be missing.</p>
      )}
    </div>
  )
}
