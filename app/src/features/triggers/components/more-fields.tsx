import type { ReactNode } from 'react'
import { Input } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { Segmented } from '@/components/ui/segmented'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import type { FormDraft, FormProblems } from '../model/form'
import { Wrong } from './question'

const ENDS: [FormDraft['ends'], string][] = [
  ['done', 'When done'],
  ['count', 'After a number of runs'],
  ['date', 'On a date'],
  ['never', 'Never'],
]

/** What More holds now, so that folded it still says it. */
export function moreText(d: FormDraft, name: string, mixed: string): string {
  const ends = {
    done: 'ends when done',
    count: `ends after ${d.count} runs`,
    date: `ends ${d.lastDay}`,
    never: 'never ends',
    mixed: `ends: ${mixed}`,
  }
  const timer = d.when !== 'outside'
  return [
    name,
    d.when === 'repeats' || d.when === 'session' ? ends[d.ends] : null,
    d.when === 'session' && !d.holdBack ? 'not held back' : null,
    timer && d.kind === 'deliver' && d.fresh === 'quiet' ? 'after an hour of quiet' : null,
    timer && d.kind !== 'notify' && d.tell === 'needs' ? 'tells on failure or need' : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

/** All the form has beside its three questions. `mixed`: how the plan ends when several ends are set at once (an
 *  agent can), as words; `children`: what only one from outside has. */
export function MoreFields({
  draft: d,
  name,
  set,
  errors,
  mixed,
  today,
  mayLetGo,
  children,
}: {
  draft: FormDraft
  name: string
  set: (patch: Partial<FormDraft>) => void
  errors: FormProblems
  mixed: string
  today: string
  /** the owner made it: they can let it run as much as it does */
  mayLetGo: boolean
  children?: ReactNode
}) {
  return (
    <div className="flex flex-col gap-4">
      <Label>
        Name
        <Input
          value={name}
          onChange={(e) => set({ name: e.target.value, named: true })}
          autoCapitalize="none"
          spellCheck={false}
          aria-invalid={!!errors.name}
        />
        <Wrong>{errors.name}</Wrong>
      </Label>
      {d.when === 'repeats' || d.when === 'session' ? (
        <div className="flex flex-col gap-2">
          <Label>
            Ends
            <Select value={d.ends} onChange={(e) => set({ ends: e.target.value as FormDraft['ends'] })}>
              {mixed ? <option value="mixed">{mixed}</option> : null}
              {ENDS.filter(([value]) => value !== 'done' || d.kind !== 'notify' || d.when === 'outside' || d.ends === 'done').map(
                ([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ),
              )}
            </Select>
          </Label>
          {d.ends === 'count' ? (
            <div className="flex items-center gap-2">
              <span className={ink.body}>After</span>
              <Input
                aria-label="Runs"
                inputMode="numeric"
                className="w-24"
                value={d.count}
                onChange={(e) => set({ count: e.target.value })}
                aria-invalid={!!errors.count}
              />
              <span className={ink.body}>runs</span>
            </div>
          ) : d.ends === 'date' ? (
            <Input
              type="date"
              aria-label="Last day"
              min={today}
              value={d.lastDay}
              onChange={(e) => set({ lastDay: e.target.value })}
              aria-invalid={!!errors.lastDay}
            />
          ) : null}
          <Wrong>{errors.count ?? errors.lastDay}</Wrong>
        </div>
      ) : null}
      {d.when !== 'outside' && d.kind === 'deliver' && d.fresh && d.fresh !== 'off' ? (
        <div className="flex flex-col gap-1.5">
          <span className={ink.label}>Start fresh</span>
          <Segmented
            aria-label="Start fresh"
            value={d.fresh}
            options={[
              { value: 'quiet', label: 'After an hour of quiet' },
              { value: 'always', label: 'Always' },
            ]}
            onChange={(fresh) => set({ fresh })}
          />
          <p className={ink.meta}>Quiet: you have not written in the session for an hour. Until then the run waits.</p>
        </div>
      ) : null}
      {d.when === 'outside' || d.kind === 'notify' ? null : (
        <div className="flex flex-col gap-1.5">
          <span className={ink.label}>Tell me</span>
          <Segmented
            aria-label="Tell me"
            value={d.tell}
            options={[
              { value: 'always', label: 'Always' },
              { value: 'needs', label: 'Only on failure or need' },
            ]}
            onChange={(tell) => set({ tell })}
          />
        </div>
      )}
      {d.when === 'session' && mayLetGo ? (
        <label className={`${ink.label} flex items-center justify-between gap-3`}>
          <span className="flex flex-col">
            Hold back when it runs a lot without you
            <span className={ink.aside}>Pauses after 10 rounds in an hour, slows down after 50 runs in a day.</span>
          </span>
          <Switch
            checked={d.holdBack}
            onCheckedChange={(holdBack) => set({ holdBack })}
            aria-label="Hold back when it runs a lot without you"
          />
        </label>
      ) : null}
      {children}
    </div>
  )
}
