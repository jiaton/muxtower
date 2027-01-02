import { useMemo, useState } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import { Input } from '@/components/ui/input'
import { Segmented } from '@/components/ui/segmented'
import { Select } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import type { RuntimeInfo, Session } from '@/lib/api/types'
import type { Daemon } from '@/lib/daemons/types'
import { whenOf, type FormDraft, type FormProblems } from '../model/form'
import { canStartFresh, modeNote } from '../model/places'
import { resolvedText, runsUnguarded, sessionsFor, targetsOf } from '../model/targets'
import { runsADay } from '../model/timing'
import { BYPASS_WARNING, FolderField, NotifyFields } from './action-fields'
import { Question, Wrong } from './question'

const KINDS: { value: FormDraft['kind']; label: string }[] = [
  { value: 'deliver', label: 'A session' },
  { value: 'start', label: 'New session' },
  { value: 'notify', label: 'Only a push' },
]
const OTHER = ' other'
/** From here on a schedule's cost is said. */
const OFTEN = 24

/** What a schedule costs, as far as it is known: how often, and the session's own last known context. */
function costText(draft: FormDraft, found: Session[]): string | null {
  if (draft.when !== 'outside' && draft.fresh && draft.fresh !== 'off') return null // each begins anew
  const when = whenOf(draft)
  const runs = when ? runsADay(when) : 0
  if (!(runs >= OFTEN)) return null
  const tokens = found.length === 1 ? found[0]!.context?.tokens : undefined
  const each = 'Each sends this whole conversation again'
  return `${runs.toLocaleString('en-US')} runs a day. ${each}${tokens ? `: ${tokens.toLocaleString('en-US')} tokens now.` : '.'}`
}

/** Where it goes: into a session, by itself or by its role; a new one each time; or only a push. `places`: this hub's
 *  timers have all three (`hasPlaces`), as those from outside always do. `hubs`: to choose from, where there are several. */
export function WhereFields({
  draft: d,
  set,
  errors,
  places,
  sessions,
  runtimes,
  there,
  hubs,
  hub,
  onHub,
}: {
  draft: FormDraft
  set: (patch: Partial<FormDraft>) => void
  errors: FormProblems
  places: boolean
  sessions: Session[]
  runtimes: RuntimeInfo[]
  /** the chosen machine's own; none: not known now */
  there?: RuntimeInfo[]
  hubs: readonly Daemon[]
  hub: string
  onHub: (id: string) => void
}) {
  const outside = d.when === 'outside'
  const all = outside || places
  const kind = all ? d.kind : 'deliver'
  const { roles, byProject, values } = useMemo(() => {
    const targets = targetsOf(sessions)
    const projects = new Map(sessions.map((s) => [s.id, s.project ?? '']))
    const own = targets.filter((t) => projects.has(t.value))
    const groups = new Map<string, typeof own>()
    for (const t of own) groups.set(projects.get(t.value)!, [...(groups.get(projects.get(t.value)!) ?? []), t])
    return {
      roles: targets.filter((t) => !projects.has(t.value)),
      byProject: [...groups].sort(([a], [b]) => (a ? (b ? a.localeCompare(b) : -1) : 1)),
      values: new Set(targets.map((t) => t.value)),
    }
  }, [sessions])
  const to = d.to.trim()
  // A role nobody has now is shown as typed.
  const [typing, setTyping] = useState(() => to.includes('@') && !values.has(to))
  const found = sessionsFor(to, sessions)
  const cost = costText(d, found)
  const timers = places && !outside
  const fresh = canStartFresh(found)
  const isFresh = !!d.fresh && d.fresh !== 'off'
  const mode =
    timers && kind === 'start'
      ? modeNote(
          (there ?? runtimes).find((r) => r.name === d.runtime),
          !!there,
          d.mode,
        )
      : null
  return (
    <Question title="Where">
      {hubs.length > 1 ? (
        <Select aria-label="Hub" value={hub} onChange={(e) => onHub(e.target.value)}>
          {hubs.map((h) => (
            <option key={h.id} value={h.id}>
              {h.name}
            </option>
          ))}
        </Select>
      ) : null}
      {all ? <Segmented aria-label="Where" value={d.kind} options={KINDS} onChange={(next) => set({ kind: next })} /> : null}
      {kind === 'start' ? (
        <>
          <FolderField draft={d} set={set} />
          {mode ? (
            <p className={mode.stands ? ink.noteWarning : ink.meta}>
              Permission mode: {mode.label}
              {mode.above ? ', above your default' : ''}
            </p>
          ) : null}
        </>
      ) : kind === 'notify' ? (
        <NotifyFields timer={timers} />
      ) : (
        <>
          <Select
            aria-label="Session"
            value={typing ? OTHER : to}
            aria-invalid={!!errors.to}
            onChange={(e) => {
              setTyping(e.target.value === OTHER)
              if (e.target.value !== OTHER) set({ to: e.target.value })
            }}
          >
            {to ? null : <option value="">Choose a session</option>}
            {/* what it is aimed at stays a choice when nobody is there now */}
            {to && !values.has(to) && !typing ? <option value={to}>{to}</option> : null}
            {byProject.map(([project, own]) => (
              <optgroup key={project} label={project || 'No project'}>
                {own.map((t) => (
                  <option key={t.value} value={t.value}>
                    {/* chosen, its group is not seen: the project's short name goes with it */}
                    {project ? `${t.hint} · ${project.split('/').at(-1)}` : t.hint}
                  </option>
                ))}
              </optgroup>
            ))}
            <optgroup label="By role, whoever has it">
              {roles.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.value}
                </option>
              ))}
              <option value={OTHER}>Another role…</option>
            </optgroup>
          </Select>
          {typing ? (
            <Input
              aria-label="Role"
              placeholder="role@project"
              value={d.to}
              onChange={(e) => set({ to: e.target.value })}
              autoCapitalize="none"
              spellCheck={false}
              aria-invalid={!!errors.to}
            />
          ) : null}
          <Wrong>{errors.to}</Wrong>
          {to && !found.length ? <p className={ink.meta}>No such session or role now.</p> : null}
          {to.includes('@') && found.length ? <p className={ink.meta}>{resolvedText(found)}</p> : null}
          {outside && found.some((s) => runsUnguarded(s, runtimes)) ? <Banner tone="warning">{BYPASS_WARNING}</Banner> : null}
          {cost ? <p className={ink.noteWarning}>{cost}</p> : null}
          {cost && timers ? (
            <div className="flex flex-wrap gap-2">
              {fresh ? (
                <Button variant="outline" size="sm" onClick={() => set({ fresh: 'quiet' })}>
                  Fresh start first
                </Button>
              ) : null}
              <Button variant="outline" size="sm" onClick={() => set({ kind: 'start' })}>
                New session
              </Button>
            </div>
          ) : null}
          {timers && !cost && (fresh || isFresh) ? (
            <label className={`${ink.label} flex items-center justify-between gap-3`}>
              <span className="flex flex-col">
                Fresh start first
                <span className={ink.aside}>A new conversation each time, in the same session</span>
              </span>
              <Switch checked={isFresh} onCheckedChange={(on) => set({ fresh: on ? 'quiet' : 'off' })} aria-label="Fresh start first" />
            </label>
          ) : null}
        </>
      )}
    </Question>
  )
}
