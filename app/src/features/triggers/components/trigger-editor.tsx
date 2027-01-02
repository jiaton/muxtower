import { FlaskConical, KeyRound } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { Dialog, DialogContent, DialogFoot } from '@/components/ui/dialog'
import { Disclosure } from '@/components/ui/disclosure'
import { Textarea } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/cn'
import { ApiError } from '@/lib/api/client'
import type { Trigger } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { useNodeNames, useNodes } from '@/lib/daemons/use-nodes'
import { useNow } from '@/lib/use-now'
import { useRuntimes } from '@/features/sessions/api/use-session-mutations'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { useCheck, useCreateTrigger, useRotateSecret, useStartModes, useTimers, useTriggers, useUpdateTrigger } from '../api/use-triggers'
import { useLayer } from '../hooks/use-layer'
import { lengthOf, MAX_PUSHED } from '../model/draft'
import { circleText } from '../model/events'
import { examplesFor, filledBy, withExample, type Example } from '../model/examples'
import {
  changed,
  checkOf,
  fitted,
  formOf,
  formProblems,
  nameFrom,
  newForm,
  newTrigger,
  timeHere,
  type FormDraft,
  type Opened,
} from '../model/form'
import { canStartFresh, hasEvents, hasPlaces } from '../model/places'
import { sessionsFor } from '../model/targets'
import { endsText, isUnreadable } from '../model/timing'
import { goneOf, NOTHING_WATCHED } from '../model/watched'
import { clockNote, here, readable, wallClock, zoneNote } from '../model/zone'
import { AskAgent } from './ask-agent'
import { ExampleRow } from './examples'
import { StartFields } from './action-fields'
import { FilterRows } from './filter-rows'
import { LimitFields } from './limit-fields'
import { MoreFields, moreText } from './more-fields'
import { Question, Wrong } from './question'
import { SecretPanel } from './secret-panel'
import { TestPanel } from './test-panel'
import { WhenFields } from './when-fields'
import { WhereFields } from './where-fields'

const WIDE = 'sm:max-w-xl'
const MORE = ['name', 'count', 'lastDay', 'message', 'filter', 'dedupe', 'rate'] as const

/**
 * A trigger's form, for a new one and for one that is there: When, Where, What; the rest under More. What is typed is
 * held here alone, as the trigger was when it opened: a list read again, a hub that goes away or a page folded does not
 * touch it. Nothing is said wrong until a save is tried.
 *
 * `hubs`: where a new one can be made, the first chosen. `to`: the session whose sheet it is opened in. `example`: what it begins
 * filled in with.
 */
export function TriggerEditor({
  hubs,
  trigger,
  to,
  example: begins,
  onClose,
  onShowSetting,
}: {
  hubs: readonly Daemon[]
  trigger?: Trigger
  to?: string
  example?: Example
  onClose: () => void
  /** shows the setting a new session's mode comes from (the form closes first) */
  onShowSetting?: (daemonId: string) => void
}) {
  const now = useNow()
  const layer = useLayer()
  const [daemonId, setDaemonId] = useState(hubs[0]!.id)
  const timers = useTimers(daemonId).data
  const [was] = useState<Opened | undefined>(() => trigger && { trigger, form: formOf(trigger, Date.now()) })
  const hubZone = was?.trigger.plan?.zone ?? timers?.zone
  const zone = readable(hubZone)
  // Only what was typed, over what it began with: a new one's first time follows the hub's zone, known a moment later.
  const [start] = useState(Date.now)
  const [typed, setTyped] = useState<Partial<FormDraft>>({})
  const [example, setExample] = useState(begins)
  const draft: FormDraft = { ...(was?.form ?? newForm(start, zone, to)), ...(example ? filledBy(example, to) : {}), ...typed }
  const set = (patch: Partial<FormDraft>) => setTyped((d) => ({ ...d, ...patch }))
  const [tried, setTried] = useState(false)
  const [more, setMore] = useState(false)
  const [asking, setAsking] = useState<'test' | 'rotate' | null>(null)
  const [askedZone, setAskedZone] = useState('')

  const entries = useSessionEntries().entries
  const sessions = useMemo(() => entries.filter((e) => e.daemon.id === daemonId).map((e) => e.session), [entries, daemonId])
  const runtimes = useRuntimes(daemonId).data ?? []
  const modes = useStartModes(daemonId).data ?? []
  const machines = useNodeNames(daemonId)
  const nodes = useNodes(daemonId).data
  const others = useTriggers(daemonId).data
  const create = useCreateTrigger(daemonId)
  const update = useUpdateTrigger(daemonId)
  const rotate = useRotateSecret(daemonId)

  // A timer stays one; so does one from outside. A hub from before timers makes only those.
  const plan = was?.trigger.plan
  const events = hasEvents(timers) || !!plan?.events ? (['session'] as const) : []
  const kinds: FormDraft['when'][] =
    was && !plan
      ? ['outside']
      : was
        ? ['once', 'repeats', ...events]
        : timers === null
          ? ['outside']
          : ['once', 'repeats', ...events, 'outside']
  const taken = useMemo(() => (others ?? []).map((t) => t.name), [others])
  const asked = { ...draft, when: kinds.includes(draft.when) ? draft.when : kinds[0]! }
  // One that has such a place keeps it, also while the hub has not said yet what its timers can do.
  const places = hasPlaces(timers) || (!!plan && was?.trigger.action.kind !== 'deliver')
  const into = sessionsFor(asked.to, sessions)
  const fit = fitted(asked, {
    places,
    fresh: !into.length || canStartFresh(into), // with nobody there now, what it was set to stays
    keepsDone: was?.form.ends === 'done',
    mode: modes.find((m) => m.runtime === asked.runtime)?.mode ?? '',
  })
  const d: FormDraft = fit.named ? fit : { ...fit, name: nameFrom(fit, taken) }
  const outside = d.when === 'outside'
  // What the chosen machine has, by its own word; one that is away says nothing.
  const there = d.machine ? nodes?.find((n) => n.name === d.machine && n.online)?.runtimes : runtimes
  const pushes = !outside && d.kind === 'notify'
  const length = lengthOf(d.instruction)
  const what = pushes ? 'What the push says' : 'What'
  const gone = goneOf(d.watched, sessions, was?.trigger.watched?.first)
  const found = formProblems(d, now, zone, was, gone)
  const errors = tried ? found : {}
  const { error, isPending } = was ? update : create
  // Neither the hub nor this browser could name a zone: the owner does.
  const noZone = !outside && !timers?.zone && error instanceof ApiError && error.status === 400
  const mixed = was?.form.ends === 'mixed' ? endsText(plan!.ends, zoneNote(plan!.zone, now)) : ''
  const starts = !!plan?.ended || (!!was && isUnreadable(was.trigger))
  const circle = circleText(useCheck(daemonId, checkOf(d, was?.trigger.id))?.round_with)

  const save = () => {
    setTried(true)
    if (Object.keys(found).length) {
      if (MORE.some((field) => found[field])) setMore(true)
      return
    }
    const browserZone = askedZone || here()
    if (was) update.mutate({ id: was.trigger.id, patch: changed(d, was, browserZone) }, { onSuccess: onClose })
    else create.mutate(newTrigger(d, browserZone, hubZone), { onSuccess: ({ secret }) => secret || onClose() })
  }

  const made = create.data
  const secret = made?.secret ?? rotate.data
  return (
    <Dialog key={layer} open onOpenChange={(open) => !open && onClose()}>
      <DialogContent title={made ? `${made.trigger.name} is ready` : was ? `Edit ${was.trigger.name}` : 'New trigger'} className={WIDE}>
        {secret ? (
          <SecretPanel
            daemonId={daemonId}
            trigger={made?.trigger ?? was!.trigger}
            secret={secret}
            onDone={() => (made ? onClose() : rotate.reset())}
          />
        ) : (
          <form
            className="flex flex-col gap-4"
            noValidate
            onSubmit={(e) => {
              e.preventDefault()
              save()
            }}
          >
            {was || !timers ? null : (
              <>
                <AskAgent />
                <ExampleRow
                  examples={examplesFor(timers)}
                  picked={example?.id}
                  onPick={(picked) => {
                    setExample(picked)
                    setTyped((d) => withExample(d, picked))
                  }}
                />
              </>
            )}
            <WhenFields
              draft={d}
              set={set}
              errors={errors}
              kinds={kinds}
              sessions={sessions}
              gone={gone}
              today={wallClock(now, zone).day}
              city={clockNote(hubZone, d.when === 'once' ? 'moment' : 'days', now)}
              mine={timeHere(d, hubZone, now)}
            />
            <WhereFields
              draft={d}
              set={set}
              errors={errors}
              places={places}
              sessions={sessions}
              runtimes={runtimes}
              there={there}
              hubs={hubs}
              hub={daemonId}
              onHub={(id) => {
                setDaemonId(id)
                set({ to: '', machine: '', watched: { ...d.watched, sessions: NOTHING_WATCHED.sessions, project: null } }) // another hub's sessions and computers
              }}
            />
            {outside && d.kind === 'notify' ? null : (
              <Question title={what}>
                <Textarea
                  aria-label={what}
                  rows={3}
                  placeholder={pushes ? 'Time to stand up for a minute' : 'What the agent should do'}
                  value={d.instruction}
                  onChange={(e) => set({ instruction: e.target.value })}
                  aria-invalid={!!errors.instruction}
                />
                {pushes ? (
                  <span className={cn(length > MAX_PUSHED ? ink.noteDanger : ink.meta, ink.count, 'self-end')}>
                    {length} of {MAX_PUSHED} characters
                  </span>
                ) : null}
                <Wrong>{errors.instruction}</Wrong>
              </Question>
            )}
            <Disclosure
              id="trigger-more"
              level={3}
              title="More"
              open={more}
              onOpenChange={setMore}
              aside={more ? null : <span className={cn(ink.meta, 'min-w-0 truncate')}>{moreText(d, d.name, mixed)}</span>}
            >
              <MoreFields
                draft={d}
                name={d.name}
                set={set}
                errors={errors}
                mixed={mixed}
                today={wallClock(now, zone).day}
                mayLetGo={!was?.trigger.origin?.session_id}
              >
                {d.kind === 'start' ? (
                  <StartFields
                    draft={d}
                    set={set}
                    errors={errors}
                    sessions={sessions}
                    runtimes={there ?? runtimes}
                    machines={machines}
                    hub={hubs.find((h) => h.id === daemonId)?.name ?? 'hub'}
                    modes={modes}
                    onShowSetting={onShowSetting && (() => onShowSetting(daemonId))}
                    folder={false}
                    timer={!outside}
                  />
                ) : null}
                {outside ? (
                  <>
                    <FilterRows value={d.filter} onChange={(filter) => set({ filter })} />
                    <Wrong>{errors.filter}</Wrong>
                    <LimitFields draft={d} set={set} errors={errors} />
                    {was ? (
                      <div className="flex flex-wrap gap-2">
                        <Button variant="outline" size="sm" onClick={() => setAsking('test')}>
                          <FlaskConical /> Test
                        </Button>
                        <Button variant="outline" size="sm" onClick={() => setAsking('rotate')}>
                          <KeyRound /> New secret
                        </Button>
                      </div>
                    ) : null}
                  </>
                ) : null}
              </MoreFields>
            </Disclosure>
            {noZone ? (
              <Label>
                Time zone
                <Select value={askedZone} onChange={(e) => setAskedZone(e.target.value)}>
                  <option value="">Pick yours</option>
                  {Intl.supportedValuesOf('timeZone').map((z) => (
                    <option key={z}>{z}</option>
                  ))}
                </Select>
              </Label>
            ) : null}
            <DialogFoot>
              {error ? <Banner tone="error">{error.message}</Banner> : null}
              {circle ? <p className={ink.hint}>{circle}</p> : null}
              <Button type="submit" className="self-end" disabled={isPending}>
                {was ? (starts ? 'Save and start' : 'Save') : 'Create'}
              </Button>
            </DialogFoot>
          </form>
        )}
        {/* Outside the form: what these send is not the form's to send. */}
        {asking === 'test' && was ? (
          <Dialog open onOpenChange={(open) => !open && setAsking(null)}>
            <DialogContent title={`Test ${was.trigger.name}`} className={WIDE}>
              <TestPanel daemonId={daemonId} trigger={was.trigger} />
            </DialogContent>
          </Dialog>
        ) : asking === 'rotate' && was ? (
          <ConfirmDialog
            // the old secret can never work again: whatever sends events breaks until it is given the new one
            weight="destructive"
            title={`A new secret for ${was.trigger.name}?`}
            description="The old one stops working at once: whatever sends it events needs the new one."
            action={
              <>
                <KeyRound /> New secret
              </>
            }
            progress={rotate}
            onConfirm={() => rotate.mutate(was.trigger.id, { onSuccess: () => setAsking(null) })}
            onCancel={() => setAsking(null)}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
