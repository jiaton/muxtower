import type { Trigger } from '@/lib/api/types'
import { folderLabelForPath } from '@/lib/folder-paths'

const NO_SESSION: Record<NonNullable<Trigger['no_session']>, string> = {
  nobody: 'nobody has this role',
  several: 'several have this role',
  gone: 'session gone',
  archived: 'session archived',
}

/** Said after its session's name. */
export const FRESH_FIRST = ', fresh start first'

/** What one does for the session that sets it off: "wakes planner", "a new session in ~/code/shop", "a push to you"; and that it
 *  does not now. */
export function doesThere(t: Trigger, nameOf: (sessionId: string) => string | undefined): string {
  const { action } = t
  const does =
    action.kind === 'notify'
      ? 'a push to you'
      : action.kind === 'start'
        ? `a new session in ${folderLabelForPath(action.cwd) ?? '~'}`
        : `wakes ${action.to.includes('@') ? action.to : (nameOf(t.session_id ?? action.to) ?? action.to)}`
  const not = t.approval.state === 'pending' ? 'not approved yet' : t.enabled ? '' : 'paused'
  return [does, not].filter(Boolean).join(' · ')
}

/** Where a trigger goes: a session by its name (`nameOf`), a role as it was written, and why it means no session now;
 *  and that it starts fresh there; a new one's folder; or only a push. */
export function whereText(t: Trigger, nameOf: (sessionId: string) => string | undefined): string {
  if (t.action.kind === 'start') return `new in ${folderLabelForPath(t.action.cwd) ?? '~'}`
  if (t.action.kind === 'notify') return 'only a push'
  const { to } = t.action
  const named = to.includes('@') ? to : (nameOf(t.session_id ?? to) ?? to)
  if (t.no_session) return `${named}, ${NO_SESSION[t.no_session]}`
  return t.plan?.fresh && t.plan.fresh !== 'off' ? named + FRESH_FIRST : named
}
