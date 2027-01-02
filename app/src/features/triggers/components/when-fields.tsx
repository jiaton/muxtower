import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { chip } from '@/components/ui/chip'
import { Input } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Segmented } from '@/components/ui/segmented'
import { Select } from '@/components/ui/select'
import { cn } from '@/lib/cn'
import { WEEK, type FormDraft, type FormProblems } from '../model/form'
import { DAY_NAMES } from '../model/timing'
import { dayAfter } from '../model/zone'
import type { Session } from '@/lib/api/types'
import type { Unseen } from '../model/watched'
import { Question, Wrong } from './question'
import { WatchFields } from './watch-fields'

const KINDS: { value: FormDraft['when']; label: string }[] = [
  { value: 'once', label: 'Once' },
  { value: 'repeats', label: 'Repeats' },
  { value: 'session', label: 'A session…' },
  { value: 'outside', label: 'From outside' },
]

/** When it goes off. `kinds`: what it can be (a timer stays one, and so does one from outside); `today`: the day now
 *  where its clock is; `city`: whose clock, where it is not the reader's, and
 *  `mine`: the time here then. */
export function WhenFields({
  draft: d,
  set,
  errors,
  kinds,
  sessions,
  unseen,
  today,
  city,
  mine,
}: {
  draft: FormDraft
  set: (patch: Partial<FormDraft>) => void
  errors: FormProblems
  kinds: readonly FormDraft['when'][]
  sessions: readonly Session[]
  /** those it names that are not there to pick (`unseenOf`) */
  unseen: ReadonlyMap<string, Unseen>
  today: string
  city: string | null
  mine: string
}) {
  const tomorrow = dayAfter(today)
  const [picking, setPicking] = useState(false)
  const named = d.day === today ? 'today' : d.day === tomorrow ? 'tomorrow' : 'other'
  const other = picking || named === 'other'
  const time = (
    <Input
      type="time"
      aria-label="Time"
      className="w-36 shrink-0"
      value={d.time}
      onChange={(e) => set({ time: e.target.value })}
      aria-invalid={!!errors.when}
    />
  )
  return (
    <Question title="When">
      {kinds.length > 1 ? (
        <Segmented
          aria-label="When"
          value={d.when}
          options={KINDS.filter((k) => kinds.includes(k.value))}
          onChange={(when) => set({ when })}
        />
      ) : null}
      {d.when === 'once' ? (
        <>
          <div className="flex items-center gap-2">
            <Select
              aria-label="Day"
              value={other ? 'other' : named}
              onChange={(e) => {
                setPicking(e.target.value === 'other')
                if (e.target.value !== 'other') set({ day: e.target.value === 'today' ? today : tomorrow })
              }}
            >
              <option value="today">Today</option>
              <option value="tomorrow">Tomorrow</option>
              <option value="other">Another day…</option>
            </Select>
            {time}
          </div>
          {other ? <Input type="date" aria-label="Date" min={today} value={d.day} onChange={(e) => set({ day: e.target.value })} /> : null}
        </>
      ) : d.when === 'repeats' ? (
        <>
          <div className="flex items-center gap-2">
            {d.unit === 'days' ? null : (
              <>
                <span className={ink.body}>Every</span>
                <Input
                  aria-label="Every"
                  inputMode="numeric"
                  className="w-16 shrink-0"
                  value={d.every}
                  onChange={(e) => set({ every: e.target.value })}
                  aria-invalid={!!errors.when}
                />
              </>
            )}
            <Select aria-label="Unit" value={d.unit} onChange={(e) => set({ unit: e.target.value as FormDraft['unit'] })}>
              {d.unit === 'seconds' ? <option value="seconds">seconds</option> : null}
              <option value="minutes">minutes</option>
              <option value="hours">hours</option>
              <option value="days">On days, at a time</option>
            </Select>
            {d.unit === 'days' ? time : null}
          </div>
          {d.unit === 'days' ? (
            <div role="group" aria-label="Days" className="flex flex-wrap justify-between gap-y-2">
              {WEEK.map((day) => {
                const on = d.days.includes(day)
                return (
                  <Button
                    key={day}
                    variant="plain"
                    aria-pressed={on}
                    className={cn(chip({ kind: 'choice' }), 'px-2')}
                    onClick={() => set({ days: on ? d.days.filter((x) => x !== day) : [...d.days, day] })}
                  >
                    {DAY_NAMES[day]}
                  </Button>
                )
              })}
            </div>
          ) : null}
        </>
      ) : d.when === 'session' ? (
        <WatchFields value={d.watched} set={(watched) => set({ watched })} errors={errors} sessions={sessions} unseen={unseen} />
      ) : (
        <p className={ink.hint}>A webhook, or a script.{kinds.length > 1 ? ' Its address and secret show once it is created.' : ''}</p>
      )}
      {city && (d.when === 'once' || (d.when === 'repeats' && d.unit === 'days')) ? (
        <p className={ink.meta}>{`${city} time ${mine}`.trim()}</p>
      ) : null}
      <Wrong>{errors.when}</Wrong>
      <Wrong>{errors.days}</Wrong>
    </Question>
  )
}
