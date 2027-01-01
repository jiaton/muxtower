import { CircleAlert, CircleCheck, CircleHelp, Clock, Minus, SkipForward, type LucideIcon } from 'lucide-react'
import { ink } from '@/components/ui/intents'
import { cn } from '@/lib/cn'
import type { Result } from '../model/timing'

const MARKS: Record<Result, [LucideIcon, string]> = {
  nothing_new: [Minus, ink.quiet],
  finished: [CircleCheck, ink.success],
  failed: [CircleAlert, ink.danger],
  skipped: [SkipForward, ink.quiet],
  not_known: [CircleHelp, ink.quiet],
}

/** A run's result as a sign beside its word; a clock for one that has none yet. */
export function ResultMark({ result, className }: { result: Result | null; className?: string }) {
  const [Icon, tone] = result ? MARKS[result] : [Clock, ink.quiet]
  return <Icon aria-hidden className={cn('shrink-0', tone, className)} />
}
