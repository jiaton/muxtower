import { Check, Pencil, ShieldQuestionMark, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { DetailItem, DetailList } from '@/components/ui/detail-list'
import { ink, look } from '@/components/ui/intents'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import type { Session, Trigger } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { folderLabelForPath } from '@/lib/folder-paths'
import { useNow } from '@/lib/use-now'
import { stillWaits, useDecideTrigger, useTriggers } from '../api/use-triggers'
import { fireCommand, limitsSummary } from '../model/summary'
import { doingText } from '../model/events'
import { scheduleText, wholeEnd } from '../model/timing'
import { sessionsFor } from '../model/targets'
import { EditTrigger } from './edit-trigger'
import { WatchedNow } from './watched-now'

/** A session said for the owner: its name, then role@project when it has them. */
function said(session: Session | undefined, fallback: string): string {
  if (!session) return fallback
  const where = session.team_role && session.project ? `${session.team_role}@${session.project}` : session.project
  return where ? `${session.name} (${where})` : session.name
}

/** Whom a deliver action reaches: a session by its id as `said`; a role as role@project, with who holds it now
 *  ("lead@acme (currently: Planner)"), since it follows the role, not that session. */
export function reachesText(to: string, sessions: Session[]): string {
  const found = sessionsFor(to, sessions)
  if (!to.includes('@')) return said(found[0], to)
  const now = found.map((s) => s.name).join(', ')
  return now ? `${to} (currently: ${now})` : `${to} (nobody holds it now)`
}

/** What a timer's new sessions run in, as the owner must see it before they approve: a mode above their default stands
 *  out, and so does one its agent no longer has. */
function ModeSaid({ started }: { started: NonNullable<Trigger['started']> }) {
  const { mode_label: label, above_default: above, mode_there: there } = started
  if (there && !above) return <>{label}</>
  return (
    <span className={ink.asking}>
      {label}
      {there ? ', above your default' : ': its agent has no such mode now'}
    </span>
  )
}

/** The hub's sessions, to name who made a trigger and whom it reaches. */
function useHubSessions(daemonId: string): Session[] {
  const { entries } = useSessionEntries()
  return entries.filter((e) => e.daemon.id === daemonId).map((e) => e.session)
}

/**
 * One trigger an agent made, waiting for the owner: its instruction (what the agent will do with each event),
 * whom it reaches, which session made it, its limits and the command its watcher fires it with; Approve (after a
 * word of what it means), Reject, or Edit (the trigger's form: the owner's fix keeps its approval, given next).
 * Until approved its events are logged and dropped. A timer with new sessions says when, where and in which mode
 * instead: nothing comes in from outside, and no command fires it. It shows all that the approval is for;
 * where the hub does not tell the mode, it cannot be given.
 */
export function TriggerApprovalCard({ daemonId, trigger, sessions }: { daemonId: string; trigger: Trigger; sessions: Session[] }) {
  const decide = useDecideTrigger(daemonId)
  const [confirming, setConfirming] = useState(false)
  const [editing, setEditing] = useState(false)
  const to = trigger.action.kind === 'deliver' ? trigger.action.to : null
  const target = to ? reachesText(to, sessions) : trigger.action.kind === 'start' ? 'A new session' : 'You (a notification)'
  const limits = limitsSummary(trigger)
  const now = useNow()
  const { plan, started } = trigger
  const starts = plan && trigger.action.kind === 'start' ? trigger.action : null
  const path = started?.folder ?? starts?.cwd
  const folder = path ? (folderLabelForPath(path) ?? path) : 'its default folder'
  const fresh = plan && to ? plan.fresh : 'off'
  const end = wholeEnd(trigger, now)
  const maker = trigger.origin?.session_id
  const madeBy = maker
    ? said(
        sessions.find((s) => s.id === maker),
        maker,
      )
    : 'You'
  // What was refused before may be just what is changed now.
  const edit = () => {
    decide.reset()
    setEditing(true)
  }
  const rejecting = decide.isPending && decide.variables?.decision === 'reject'
  return (
    <li className={look.askCard} data-component="trigger-approval" aria-label={`Trigger ${trigger.name}`}>
      <div className="flex flex-col gap-2 px-3 pt-3">
        <div className="flex items-center gap-1.5">
          <ShieldQuestionMark aria-hidden className="size-4" />
          <span className={ink.strong}>Approve trigger {trigger.name}?</span>
        </div>
        <p className={ink.hint}>
          An agent made it. {plan ? 'It does not run until you approve it.' : 'Until you approve it, its events are logged and dropped.'}
        </p>
        {trigger.instruction ? (
          <p className={`${look.panel} ${ink.body} p-2 break-words whitespace-pre-wrap`}>{trigger.instruction}</p>
        ) : null}
        <DetailList>
          {plan?.events ? (
            <>
              <DetailItem label="When">
                {doingText(plan.events, trigger.watched)}
                {plan.events.project ? ', new ones too' : ''}
              </DetailItem>
              <DetailItem label={plan.events.project ? 'Now' : 'Sessions'}>
                <WatchedNow daemonId={daemonId} trigger={trigger} />
              </DetailItem>
            </>
          ) : plan ? (
            <DetailItem label="When">{scheduleText(trigger, now)}</DetailItem>
          ) : null}
          <DetailItem label={starts ? 'Starts' : 'Reaches'}>{starts ? `A new session in ${folder}` : target}</DetailItem>
          {starts && started ? <DetailItem label="Machine">{started.machine}</DetailItem> : null}
          {starts ? (
            <DetailItem label="Permission mode">
              {started ? <ModeSaid started={started} /> : <span className={ink.asking}>not known, so it cannot be approved</span>}
            </DetailItem>
          ) : null}
          {end ? <DetailItem label="Ends">{end}</DetailItem> : null}
          {fresh && fresh !== 'off' ? (
            <DetailItem label="Before each">Fresh start first, {fresh === 'quiet' ? 'after an hour of quiet' : 'always'}</DetailItem>
          ) : null}
          {starts ? <DetailItem label="Agent">{starts.runtime}</DetailItem> : null}
          {starts?.role ? <DetailItem label="Role">{starts.role}</DetailItem> : null}
          {starts?.project ? <DetailItem label="Project">{starts.project}</DetailItem> : null}
          <DetailItem label="Made by">{madeBy}</DetailItem>
          {plan ? null : (
            <>
              <DetailItem label="Limits">{limits || 'none'}</DetailItem>
              <DetailItem label="Fired by" code copy={fireCommand(trigger.name)} copyLabel="Copy the command">
                {fireCommand(trigger.name)}
              </DetailItem>
            </>
          )}
        </DetailList>
      </div>
      <div className={`${look.answers} flex flex-col gap-2 px-3 pt-2 pb-3`} data-component="trigger-answers">
        {/* Beside the buttons: they can be pressed from the top of a long card, and why not is seen there. */}
        {decide.error && !confirming ? <Banner tone="error">{decide.error.message}</Banner> : null}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" className="mr-auto" disabled={decide.isPending} onClick={edit}>
            <Pencil /> Edit
          </Button>
          <Button variant="outline" size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ trigger, decision: 'reject' })}>
            <X /> {rejecting ? 'Rejecting…' : 'Reject'}
          </Button>
          {starts && !started ? null : (
            <Button variant="primary" size="sm" disabled={decide.isPending} onClick={() => setConfirming(true)}>
              <Check /> Approve
            </Button>
          )}
        </div>
      </div>
      {confirming ? (
        <ConfirmDialog
          // it can be undone: rejected or paused at any time
          weight="normal"
          title={`Approve ${trigger.name}?`}
          description={
            plan && started ? (
              <>
                A new session starts {scheduleText(trigger, now)} in {folder} on {started.machine}, in the mode{' '}
                <ModeSaid started={started} />. You can pause or reject it later.
              </>
            ) : plan ? (
              `It runs ${scheduleText(trigger, now)} and reaches ${target}. You can pause or reject it later.`
            ) : (
              `Each event its watcher sends reaches ${target} with this instruction. You can pause or reject it later.`
            )
          }
          action={
            <>
              <Check /> Approve
            </>
          }
          progress={decide}
          onConfirm={() =>
            decide.mutate(
              { trigger, decision: 'approve' },
              {
                onSuccess: () => setConfirming(false),
                // Nothing was approved: the card shows it as it is now, with the hub's words for why.
                onError: (error) => stillWaits(error) && setConfirming(false),
              },
            )
          }
          onCancel={() => setConfirming(false)}
        />
      ) : null}
      {editing ? <EditTrigger daemonId={daemonId} trigger={trigger} onClose={() => setEditing(false)} /> : null}
    </li>
  )
}

/** Every trigger of the hub's that waits for the owner's approval, as cards; nothing when none does. */
export function TriggerApprovals({ daemonId, className }: { daemonId: string; className?: string }) {
  const triggers = useTriggers(daemonId)
  const sessions = useHubSessions(daemonId)
  const pending = (triggers.data ?? []).filter((t) => t.approval.state === 'pending')
  if (!pending.length) return null
  return (
    <section aria-label="Triggers to approve" className={cn('flex flex-col gap-2', className)}>
      <ul className="flex flex-col gap-2">
        {pending.map((t) => (
          <TriggerApprovalCard key={t.id} daemonId={daemonId} trigger={t} sessions={sessions} />
        ))}
      </ul>
    </section>
  )
}

/** In a session's view, as its agent's prompt is: the triggers its agent made that wait for the owner (the hub
 *  lists them on the session, `trigger_approvals`), each as its card. The triggers are read again, once, when
 *  the session names one they do not show yet. */
export function SessionTriggerApprovals({ daemonId, session }: { daemonId: string; session: Session }) {
  const triggers = useTriggers(daemonId)
  const sessions = useHubSessions(daemonId)
  const asked = (session.trigger_approvals ?? []).map((a) => a.id)
  const pending = (triggers.data ?? []).filter((t) => asked.includes(t.id) && t.approval.state === 'pending')
  const behind = !!triggers.data && pending.length < asked.length && !triggers.isFetching
  const refetch = triggers.refetch
  const key = asked.join(' ')
  // Once per set of triggers named: a list that still does not show one (decided meanwhile, the session's
  // view not yet told) is not asked again and again, which would fetch without end.
  const askedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!behind || askedFor.current === key) return
    askedFor.current = key
    void refetch()
  }, [behind, key, refetch])
  if (!pending.length) return null
  return (
    <ul aria-label="Triggers to approve" className="flex flex-col gap-2">
      {pending.map((t) => (
        <TriggerApprovalCard key={t.id} daemonId={daemonId} trigger={t} sessions={sessions} />
      ))}
    </ul>
  )
}
