import { Input } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Label, LabelNote } from '@/components/ui/label'
import { Segmented } from '@/components/ui/segmented'
import { Switch } from '@/components/ui/switch'
import type { Draft } from '../model/draft'

/** What a trigger from outside lets through: a repeat dropped, and so many in an hour. */
export function LimitFields({
  draft,
  set,
  errors,
}: {
  draft: Draft
  set: (patch: Partial<Draft>) => void
  errors: Partial<Record<'dedupe' | 'rate', string>>
}) {
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className={ink.label}>Limits</legend>
      <label className="flex items-center justify-between gap-2">
        <span className={ink.body}>Drop repeats</span>
        <Switch checked={draft.dedupe} onCheckedChange={(dedupe) => set({ dedupe })} aria-label="Drop repeats" />
      </label>
      {draft.dedupe ? (
        <div className="flex flex-col gap-2">
          <Segmented
            aria-label="Repeats are told by"
            value={draft.dedupeBy}
            options={[
              { value: 'field', label: 'A payload field' },
              { value: 'key', label: "The firing's key" },
            ]}
            onChange={(dedupeBy) => set({ dedupeBy })}
          />
          {draft.dedupeBy === 'field' ? (
            <Input
              aria-label="Dedupe field"
              placeholder="id"
              value={draft.dedupeField}
              onChange={(e) => set({ dedupeField: e.target.value })}
            />
          ) : (
            <p className={ink.meta}>The key is ?key= on the URL, or --key on the command line.</p>
          )}
          <label className="flex items-center gap-2">
            <span className={ink.body}>Within</span>
            <Input
              className="w-20"
              inputMode="numeric"
              value={draft.dedupeDays}
              onChange={(e) => set({ dedupeDays: e.target.value })}
              aria-label="Days"
              aria-invalid={!!errors.dedupe}
            />
            <span className={ink.body}>days</span>
          </label>
          <span className={errors.dedupe ? ink.noteDanger : ink.meta}>
            {errors.dedupe ?? 'A firing whose key was seen within these days is dropped.'}
          </span>
        </div>
      ) : null}
      <Label>
        <span>
          Rate per hour <LabelNote>optional</LabelNote>
        </span>
        <Input
          inputMode="numeric"
          placeholder="No limit"
          value={draft.rate}
          onChange={(e) => set({ rate: e.target.value })}
          aria-invalid={!!errors.rate}
        />
        {errors.rate ? <span className={ink.noteDanger}>{errors.rate}</span> : null}
      </Label>
    </fieldset>
  )
}
