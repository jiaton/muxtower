import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { ink } from '@/components/ui/intents'
import { MetaLine } from '@/components/ui/meta-line'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import type { Session } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { useNow } from '@/lib/use-now'
import { useLayer } from '../hooks/use-layer'
import { useTriggerActions, type TriggerAction } from '../hooks/use-trigger-actions'
import { makerText } from '../model/maker'
import type { TriggerEntry } from '../model/order'
import { nextSaid, pausedItself, planText, runsADay, waitsFor, waitsForDevice } from '../model/timing'
import { whereText } from '../model/where'
import { TriggerApprovalCard } from './approval-card'
import { FiringLog } from './firing-log'
import { FreshNow } from './fresh-now'
import { RunHistory } from './run-history'
import { TriggerMenu } from './trigger-menu'

const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1)

/** What it does next, as its first line; empty for one from outside that is on: it waits for its event. */
function headline({ trigger: t }: TriggerEntry, now: number, session?: Session): string {
  const { words } = nextSaid(t, now, session)
  if (!words) return ''
  const paused = pausedItself(t)
  if (paused) return paused
  if (t.run?.reason === 'not_quiet' && session && t.enabled) return `Next: ${words}`
  if (t.run && waitsForDevice(t.run) && t.enabled) return capital(waitsFor(t.run, now))
  if (t.run && t.enabled) return [capital(words), waitsFor(t.run, now)].filter(Boolean).join(': ')
  return t.plan?.next_at && t.enabled && !t.plan.ended ? `Next: ${words}` : capital(words)
}

/** One trigger, opened: what it does next, what can be done with it, and its history (a timer's runs; the log of one
 *  from outside). One that waits for approval shows its card. */
export function TriggerOpened({ entry, onClose, onEdit }: { entry: TriggerEntry; onClose: () => void; onEdit?: () => void }) {
  const { trigger: t, daemon } = entry
  const now = useNow()
  const layer = useLayer()
  const { entries } = useSessionEntries()
  const sessions = entries.filter((e) => e.daemon.id === daemon.id).map((e) => e.session)
  const { actions, busy, error, question } = useTriggerActions(entry, onEdit)
  const asks = t.approval.state === 'pending'
  const maker = makerText(t, (id) => sessions.find((s) => s.id === id))
  const next = headline(
    entry,
    now,
    sessions.find((s) => s.id === t.session_id),
  )
  const often = t.plan?.when ? runsADay(t.plan.when) : 0
  const resume = actions.find((a) => a.id === 'resume') // beside the word that it is paused
  const button = (a: TriggerAction) => (
    <Button
      key={a.id}
      variant={a.id === 'edit' ? 'ghost' : 'outline'}
      size="sm"
      className={cn(a.id === 'edit' && 'ml-auto')}
      disabled={busy}
      onClick={a.act}
    >
      <a.icon /> {a.label}
    </Button>
  )
  return (
    <Dialog key={layer} open onOpenChange={(open) => !open && onClose()}>
      <DialogContent title={t.name} className="sm:max-w-xl" actions={<TriggerMenu entry={entry} actions={actions} />}>
        {asks ? (
          <ul>
            <TriggerApprovalCard daemonId={daemon.id} trigger={t} sessions={sessions} />
          </ul>
        ) : (
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-1">
              {next || resume ? (
                <div className="flex items-center justify-between gap-2">
                  <span className={ink.strong}>{next}</span>
                  {resume ? button(resume) : null}
                </div>
              ) : null}
              <MetaLine className="flex-wrap whitespace-normal">
                <span>{planText(t, now)}</span>
                <span className="truncate">{whereText(t, (id) => sessions.find((s) => s.id === id)?.name)}</span>
                {often > 1 ? <span className="shrink-0">{often} runs a day</span> : null}
                {maker ? <span className="shrink-0">{maker}</span> : null}
              </MetaLine>
            </div>
            <div className="flex flex-wrap gap-2">{actions.filter((a) => a !== resume).map(button)}</div>
            {question ? <FreshNow trigger={t.name} daemonId={daemon.id} {...question} /> : null}
            {error ? <Banner tone="error">{error.message}</Banner> : null}
            <section aria-label="History" className="flex flex-col gap-1">
              <h3 className={ink.eyebrow}>History</h3>
              {t.plan ? (
                <RunHistory
                  daemonId={daemon.id}
                  triggerId={t.id}
                  now={now}
                  started={t.action.kind === 'start' ? sessions : undefined}
                  onLeave={onClose}
                />
              ) : (
                <FiringLog daemonId={daemon.id} triggerId={t.id} />
              )}
            </section>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
