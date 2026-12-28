/** The session list's URL search params ↔ its query. Defaults are left out of the URL. */
import { DEFAULT_GROUP, GROUP_LABEL, VIEW_LABEL, VIEWS, groupOf, type GroupBy, type SessionQuery, type View } from './query'

export interface ListSearch {
  view?: View
  group?: GroupBy
  device?: string
  folder?: string
  agent?: string
  source?: string
  account?: string
  project?: string
  q?: string
  /** The chosen chip of the second row: a group's id, or `p:<project>` (`chip-groups.ts`). */
  chip?: string
}

const pick = <T extends string>(value: unknown, allowed: readonly T[]) =>
  typeof value === 'string' && (allowed as readonly string[]).includes(value) ? (value as T) : undefined
const text = (value: unknown) => (typeof value === 'string' && value.trim() ? value : undefined)

export function parseListSearch(raw: Record<string, unknown>): ListSearch {
  return {
    view: pick(raw.view, VIEWS),
    group: groupOf(raw.group),
    device: text(raw.device),
    folder: text(raw.folder),
    agent: text(raw.agent),
    source: text(raw.source),
    account: text(raw.account),
    project: text(raw.project),
    q: text(raw.q),
    chip: text(raw.chip),
  }
}

/** The list's query: the URL's grouping, else the one kept on the device (`saved`, as an older app may have
 *  written it), else `DEFAULT_GROUP`. */
export const toQuery = (search: ListSearch, saved: unknown): SessionQuery => ({
  view: search.view ?? 'all',
  group: search.group ?? groupOf(saved) ?? DEFAULT_GROUP,
  device: search.device,
  folder: search.folder,
  agent: search.agent,
  source: search.source,
  account: search.account,
  project: search.project,
  q: search.q,
})

export interface Scope {
  view?: View
  device?: string
  folder?: string
  agent?: string
  source?: string
  account?: string
  project?: string
  /** A chip of the second row (`''`: none), chosen within the view shown. */
  chip?: string
}

/** Search params for a scope chosen in the navigation: a view, a device (and one of its folders), an
 *  agent, a source or an account. Grouping and search text stay. The two chip rows combine: a view keeps
 *  the chosen group of projects (All only clears the view), a group keeps the view, and a device, folder,
 *  agent, source or account clears the group. */
export function scopeSearch(current: ListSearch, scope: Scope): ListSearch {
  if (scope.chip !== undefined) return { group: current.group, q: current.q, view: current.view, chip: scope.chip || undefined }
  const narrowed = Boolean(scope.device || scope.folder || scope.agent || scope.source || scope.account || scope.project)
  return {
    group: current.group,
    q: current.q,
    view: scope.view === 'all' ? undefined : scope.view,
    device: scope.device,
    folder: scope.folder,
    agent: scope.agent,
    source: scope.source,
    account: scope.account,
    project: scope.project,
    chip: narrowed ? undefined : current.chip,
  }
}

/** The scope a query is narrowed to, if any. */
export const scopeOf = (query: SessionQuery): Scope | null =>
  query.device || query.folder || query.agent || query.source || query.account || query.project
    ? {
        device: query.device,
        folder: query.folder,
        agent: query.agent,
        source: query.source,
        account: query.account,
        project: query.project,
      }
    : null

/** Whether the list shows exactly this scope (the sidebar's current entry). */
export function isCurrentScope(search: ListSearch, scope: Scope): boolean {
  const view = search.view ?? 'all'
  if (scope.view)
    return !search.device && !search.folder && !search.agent && !search.source && !search.account && !search.project && view === scope.view
  return (
    search.device === scope.device &&
    search.folder === scope.folder &&
    search.agent === scope.agent &&
    search.source === scope.source &&
    search.account === scope.account &&
    search.project === scope.project &&
    view === 'all'
  )
}

/** The search of All sessions, nothing left out, as params to go to. */
export const EVERYTHING = {
  view: undefined,
  device: undefined,
  folder: undefined,
  agent: undefined,
  source: undefined,
  account: undefined,
  project: undefined,
  q: undefined,
  chip: undefined,
} satisfies Omit<ListSearch, 'group'>

/** Whether the list shows less than All sessions (its grouping hides none). */
export const narrows = (search: ListSearch): boolean => (Object.keys(EVERYTHING) as (keyof typeof EVERYTHING)[]).some((k) => search[k])

/** Whether it shows less than its chip holds: what a chosen tab puts aside, whichever chip it goes to. */
export const narrowsChip = (search: ListSearch): boolean => narrows({ ...search, chip: undefined })

/** Whether it shows more than a chip by project would: a search, a filter, another grouping. `own`: the grouping kept on
 *  the device. */
export const moreThanChip = (search: ListSearch, own: GroupBy): boolean => narrowsChip(search) || (search.group ?? own) !== 'project'

/** All of a group of projects, by project (none: All sessions), as params to go to. */
export const searchAt = (chip: string | undefined, own: GroupBy) =>
  ({ ...EVERYTHING, group: own === 'project' ? undefined : ('project' as const), chip }) satisfies ListSearch

/** The same list, whatever the order the address names its parts in. */
export const sameSearch = (a: ListSearch, b: ListSearch): boolean =>
  a.group === b.group && (Object.keys(EVERYTHING) as (keyof typeof EVERYTHING)[]).every((k) => a[k] === b[k])

/** A search in a few words, for the way back to it: what it is narrowed to, else how it is grouped. `chips`: the second
 *  row's groups, by name. */
export function wordsOf(search: ListSearch, group: GroupBy, chips: readonly { id: string; name: string }[]): string {
  const { view, chip, project, device, folder, agent, source, account, q } = search
  const chipName = chip?.startsWith('p:') ? chip.slice(2) : chips.find((c) => c.id === chip)?.name
  const parts = [
    view && view !== 'all' ? VIEW_LABEL[view] : undefined,
    chipName,
    project,
    device,
    folder?.split('/').at(-1),
    agent,
    source,
    account,
    q ? `“${q}”` : undefined,
  ].filter(Boolean)
  return parts.length ? parts.join(' · ') : `${VIEW_LABEL.all}, by ${GROUP_LABEL[group].toLowerCase()}`
}
