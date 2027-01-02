import { Link } from '@tanstack/react-router'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'
import type { Session } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { useRuns } from '../api/use-triggers'
import { historyLines } from '../model/timing'
import { ResultMark } from './result-mark'

/** A timer's runs, newest first, the equal ones with nothing to say folded into one line. `started`: its runs each start a
 *  session, and these are its hub's: a line opens the one it started, an archived one too; `onLeave`: as one is opened. */
export function RunHistory({
  daemonId,
  triggerId,
  now,
  started,
  any,
  onLeave,
}: {
  daemonId: string
  triggerId: string
  now: number
  started?: Session[]
  /** it goes by more than one session: each run says whose doing it was */
  any?: boolean
  onLeave?: () => void
}) {
  const runs = useRuns(daemonId, triggerId)
  if (!runs.data) return runs.error ? <Banner tone="error">{runs.error.message}</Banner> : <Loading label="Loading its history…" />
  const lines = historyLines(runs.data.pages.flat(), now, any)
  if (!lines.length) return <p className={ink.hint}>Not run yet.</p>
  return (
    <>
      <ul aria-label="Runs" className={cn(look.rows, 'flex flex-col')}>
        {lines.map((line) => {
          const session = line.sessionId ? started?.find((s) => s.id === line.sessionId) : undefined
          return (
            <li key={line.key} className="flex items-baseline gap-2 py-2">
              <ResultMark result={line.result} stopped={line.stopped} className="size-4 self-center" />
              <span className={cn(ink.body, 'shrink-0')}>{line.words}</span>
              {line.note ? <span className={cn(ink.meta, 'min-w-0 break-words')}>{line.note}</span> : null}
              {session ? (
                <Link
                  to="/d/$daemonId/s/$sessionId"
                  params={{ daemonId, sessionId: session.id }}
                  search={true}
                  className={cn(ink.link, 'min-w-0 truncate')}
                  onClick={onLeave}
                >
                  {session.name}
                </Link>
              ) : null}
              <span className={cn(ink.meta, ink.count, 'ml-auto shrink-0')}>{line.time}</span>
            </li>
          )
        })}
      </ul>
      {runs.hasNextPage ? (
        <Button
          variant="ghost"
          size="sm"
          className="self-start"
          disabled={runs.isFetchingNextPage}
          onClick={() => void runs.fetchNextPage()}
        >
          Show older
        </Button>
      ) : null}
    </>
  )
}
