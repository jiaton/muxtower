import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { Loading } from '@/components/ui/skeleton'
import { cn } from '@/lib/cn'
import { useRuns } from '../api/use-triggers'
import { historyLines } from '../model/timing'
import { ResultMark } from './result-mark'

/** A timer's runs, newest first, the equal ones with nothing to say folded into one line. */
export function RunHistory({ daemonId, triggerId, now }: { daemonId: string; triggerId: string; now: number }) {
  const runs = useRuns(daemonId, triggerId)
  if (!runs.data) return runs.error ? <Banner tone="error">{runs.error.message}</Banner> : <Loading label="Loading its history…" />
  const lines = historyLines(runs.data.pages.flat(), now)
  if (!lines.length) return <p className={ink.hint}>Not run yet.</p>
  return (
    <>
      <ul aria-label="Runs" className={cn(look.rows, 'flex flex-col')}>
        {lines.map((line) => (
          <li key={line.key} className="flex items-baseline gap-2 py-2">
            <ResultMark result={line.result} className="size-4 self-center" />
            <span className={cn(ink.body, 'shrink-0')}>{line.words}</span>
            {line.note ? <span className={cn(ink.meta, 'min-w-0 break-words')}>{line.note}</span> : null}
            <span className={cn(ink.meta, ink.count, 'ml-auto shrink-0')}>{line.time}</span>
          </li>
        ))}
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
