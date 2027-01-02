import { Plus, X } from 'lucide-react'
import { useMemo } from 'react'
import { Button } from '@/components/ui/button'
import { chip } from '@/components/ui/chip'
import { Select } from '@/components/ui/select'
import type { Session, SessionEvent } from '@/lib/api/types'
import { HAPPENS, MOST_WATCHED, toggled, watchable, type Unseen, type Watched, type watchProblems } from '../model/watched'
import { Wrong } from './question'

const LABELS: Record<SessionEvent, string> = { finished: 'Finished', needs_owner: 'Needs you', failed: 'Failed' }
/** An option's value for a whole project; a session's is its id. */
const ANY = 'any of '
const short = (project: string) => project.split('/').at(-1)

/** Whose turns set it off, one session, several, or any of a project; and by what, as chips. */
export function WatchFields({
  value: w,
  set,
  errors,
  sessions,
  unseen,
}: {
  value: Watched
  set: (next: Watched) => void
  errors: ReturnType<typeof watchProblems>
  sessions: readonly Session[]
  /** those named that are not there to pick (`unseenOf`) */
  unseen: ReadonlyMap<string, Unseen>
}) {
  const groups = useMemo(() => watchable(sessions), [sessions])
  const there = groups.flatMap((g) => g.sessions.map((s) => s.id))
  const known = new Set(there)
  const rows = w.project === null ? w.sessions : [ANY + w.project]
  const pick = (at: number, value: string) =>
    set(
      value.startsWith(ANY)
        ? { ...w, project: value.slice(ANY.length), sessions: [''] }
        : { ...w, project: null, sessions: rows.map((was, i) => (i === at ? value : was)) },
    )
  const projects = groups.filter((g) => g.project)
  return (
    <>
      {rows.map((id, at) => (
        <div key={at} className="flex items-center gap-2">
          <Select
            aria-label={at ? `Watched session ${at + 1}` : 'Watched session'}
            value={id}
            aria-invalid={!!errors.watched}
            onChange={(e) => pick(at, e.target.value)}
          >
            {id ? null : <option value="">Choose a session</option>}
            {/* one that is gone or away, or a project with nobody in it now, stays what it is set to, and is offered nowhere else */}
            {id && !id.startsWith(ANY) && !known.has(id) ? (
              <option value={id}>{`${unseen.get(id)?.name || 'A session'}${unseen.get(id)?.gone ? ' · gone' : ''}`}</option>
            ) : null}
            {id.startsWith(ANY) && !projects.some((g) => ANY + g.project === id) ? (
              <option value={id}>Any session of {short(id.slice(ANY.length))}</option>
            ) : null}
            {groups.map((g) => (
              <optgroup key={g.project} label={g.project || 'No project'}>
                {g.project && rows.length === 1 ? <option value={ANY + g.project}>Any session of {short(g.project)}</option> : null}
                {g.sessions
                  .filter((s) => s.id === id || !rows.includes(s.id))
                  .map((s) => (
                    <option key={s.id} value={s.id}>
                      {g.project ? `${s.name} · ${short(g.project)}` : s.name}
                    </option>
                  ))}
              </optgroup>
            ))}
          </Select>
          {rows.length > 1 ? (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={`Remove watched session ${at + 1}`}
              onClick={() => set({ ...w, sessions: rows.filter((_, i) => i !== at) })}
            >
              <X />
            </Button>
          ) : null}
        </div>
      ))}
      {w.project === null && rows.every(Boolean) && rows.length < MOST_WATCHED && there.some((id) => !rows.includes(id)) ? (
        <Button variant="ghost" size="sm" className="self-start" onClick={() => set({ ...w, sessions: [...rows, ''] })}>
          <Plus /> Another session
        </Button>
      ) : null}
      <Wrong>{errors.watched}</Wrong>
      <div role="group" aria-label="What happens" className="flex flex-wrap gap-2">
        {HAPPENS.map((one) => (
          <Button
            key={one}
            variant="plain"
            aria-pressed={w.on.includes(one)}
            className={chip({ kind: 'choice' })}
            onClick={() => set({ ...w, on: toggled(w.on, one) })}
          >
            {LABELS[one]}
          </Button>
        ))}
      </div>
      <Wrong>{errors.on}</Wrong>
    </>
  )
}
