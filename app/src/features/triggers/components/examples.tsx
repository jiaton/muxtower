import { AlarmClock } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { chip } from '@/components/ui/chip'
import { ink, look } from '@/components/ui/intents'
import { ScrollRow } from '@/components/ui/scroll-row'
import { cn } from '@/lib/cn'
import type { Example } from '../model/examples'

/** Ready-made triggers at the top of a new one's form, in one row: a tap fills the form in. */
export function ExampleRow({
  examples,
  picked,
  onPick,
}: {
  examples: readonly Example[]
  picked?: string
  onPick: (example: Example) => void
}) {
  if (!examples.length) return null
  return (
    <div role="group" aria-label="Examples">
      <ScrollRow className="gap-1.5">
        {examples.map((e) => (
          <Button key={e.id} variant="plain" aria-pressed={e.id === picked} className={chip({ kind: 'choice' })} onClick={() => onPick(e)}>
            {e.label}
          </Button>
        ))}
      </ScrollRow>
    </div>
  )
}

/** The same where there are no triggers yet, as a list: each opens the form, filled in. */
export function ExampleList({ examples, onPick }: { examples: readonly Example[]; onPick: (example: Example) => void }) {
  if (!examples.length) return null
  return (
    <ul aria-label="Examples" className={cn(look.rows, 'flex flex-col')}>
      {examples.map((e) => (
        <li key={e.id}>
          <Button variant="plain" className="flex w-full items-start gap-2 py-2 text-left" onClick={() => onPick(e)}>
            <span className={cn(ink.quiet, 'flex h-6 items-center')}>
              <AlarmClock aria-hidden className="size-4" />
            </span>
            <span className="flex min-w-0 flex-col">
              <span className={ink.body}>{e.label}</span>
              <span className={ink.meta}>{e.note}</span>
            </span>
          </Button>
        </li>
      ))}
    </ul>
  )
}
