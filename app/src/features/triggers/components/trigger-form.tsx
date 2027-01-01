import { useEffect, useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Label, LabelNote } from '@/components/ui/label'
import { Segmented } from '@/components/ui/segmented'
import { useDaemon } from '@/lib/daemons/store'
import { useNodeNames } from '@/lib/daemons/use-nodes'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { useRuntimes } from '@/features/sessions/api/use-session-mutations'
import { useStartModes } from '../api/use-triggers'
import { problems, type Draft } from '../model/draft'
import { DeliverFields, NotifyFields, StartFields } from './action-fields'
import { FilterRows } from './filter-rows'
import { LimitFields } from './limit-fields'

const KINDS: { value: Draft['kind']; label: string }[] = [
  { value: 'deliver', label: 'Deliver to a session' },
  { value: 'start', label: 'Start a session' },
  { value: 'notify', label: 'Notify' },
]

/** A trigger's settings: its name, what it does with a firing, which firings it lets through. Nothing is
 *  said wrong until a save is tried. */
export function TriggerForm({
  daemonId,
  initial,
  submitLabel,
  pending,
  error,
  onSubmit,
  footer,
  onShowSetting,
  onDraft,
}: {
  daemonId: string
  initial: Draft
  submitLabel: string
  pending: boolean
  error: Error | null
  onSubmit: (draft: Draft) => void
  /** more actions beside Save (Delete) */
  footer?: ReactNode
  /** shows the setting a start action's mode comes from (the dialog closes first) */
  onShowSetting?: () => void
  /** told what is typed, by a dialog that may open again (`useLayer`) */
  onDraft?: (draft: Draft) => void
}) {
  const [draft, setDraft] = useState(initial)
  const [tried, setTried] = useState(false)
  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }))
  useEffect(() => onDraft?.(draft))
  const daemon = useDaemon(daemonId)
  const sessions = useSessionEntries()
    .entries.filter((e) => e.daemon.id === daemonId)
    .map((e) => e.session)
  const runtimes = useRuntimes(daemonId).data ?? []
  const modes = useStartModes(daemonId).data ?? []
  const machines = useNodeNames(daemonId)
  const found = problems(draft)
  const errors = tried ? found : {}
  const fields = { draft, set, errors, sessions, runtimes, machines, hub: daemon?.name ?? 'hub', modes, onShowSetting }

  return (
    <form
      className="flex flex-col gap-4"
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        setTried(true)
        if (!Object.keys(found).length) onSubmit(draft)
      }}
    >
      <Label>
        Name
        <Input
          placeholder="deploy-failed"
          value={draft.name}
          onChange={(e) => set({ name: e.target.value })}
          autoCapitalize="none"
          spellCheck={false}
          aria-invalid={!!errors.name}
        />
        <span className={errors.name ? ink.noteDanger : ink.meta}>
          {errors.name ?? 'Lowercase letters, digits, - and _: what muxtower trigger takes.'}
        </span>
      </Label>
      <div className="flex flex-col gap-2">
        <span className={ink.label}>Action</span>
        <Segmented aria-label="Action" value={draft.kind} options={KINDS} onChange={(kind) => set({ kind })} />
      </div>
      {draft.kind === 'deliver' ? <DeliverFields {...fields} /> : draft.kind === 'start' ? <StartFields {...fields} /> : <NotifyFields />}
      {draft.kind === 'notify' ? null : (
        <Label>
          <span>
            Instruction <LabelNote>optional</LabelNote>
          </span>
          <Textarea
            rows={3}
            placeholder="What to do with each event"
            value={draft.instruction}
            onChange={(e) => set({ instruction: e.target.value })}
            aria-invalid={!!errors.instruction}
          />
          <span className={errors.instruction ? ink.noteDanger : ink.meta}>
            {errors.instruction ??
              (draft.kind === 'deliver'
                ? "Sent first, as your instruction; the event's data follows as data."
                : 'Sent before the message.')}
          </span>
        </Label>
      )}
      <FilterRows value={draft.filter} onChange={(filter) => set({ filter })} />
      {errors.filter ? <span className={ink.noteDanger}>{errors.filter}</span> : null}
      <LimitFields draft={draft} set={set} errors={errors} />
      {error ? <Banner tone="error">{error.message}</Banner> : null}
      <div className="flex items-center gap-2">
        {footer}
        <Button type="submit" className="ml-auto" disabled={pending}>
          {submitLabel}
        </Button>
      </div>
    </form>
  )
}
