import type { Session } from '@/lib/api/types'
import { belongingsOf } from './belongs'
import { OTHER } from './chip-groups'
import {
  SOURCE_LABEL,
  UNKNOWN_ACCOUNT,
  UNKNOWN_FOLDER,
  folderName,
  folderPath,
  isAssistant,
  projectOf,
  workingFolderPath,
  type SessionEntry,
} from './facets'
import { filterEntries } from './filter'
import { homeOf, worktreeOf } from './places'
import type { SessionQuery } from './query'

/** Where a new session starts, given in advance: the daemon, the computer joined to it (null: the
 *  daemon's own), the folder (empty: the machine's default) and, when it joins one, the team project. */
export interface NewSessionPreset {
  daemonId: string
  node: string | null
  cwd: string
  project?: string
  /** Chosen ahead where that computer has it: the agent, the account (its id, else its name), no terminal. */
  runtime?: string
  account?: string
  headless?: boolean
  /** The project was set (by the owner or an agent), so the new session is set to it too. Otherwise it is
   *  left to work out its own (`project_auto`): the same project for one started where its git is, and a
   *  folder outside git stays a folder, never a set project of the folder's name. */
  setProject?: true
  /** The folders to pick from when there is more than one (`cwd` is the first): where its agent works now,
   *  then where it started. */
  places?: NewSessionPlace[]
}

export interface NewSessionPlace {
  label: 'Where it works now' | 'Where it started'
  cwd: string
}

/** The computer a session runs on, as the new-session dialog names it: a node's name, or null for the
 *  daemon's own machine; undefined where no session can be started (a cloud session, a computer without
 *  muxtower). The same place the list groups it under (`deviceOf`): a node's session says its node; one
 *  on the daemon's machine says so (`on_host`), as does a terminal it runs itself; a Remote Control session
 *  elsewhere names the computer its process runs on, started there only when that one is a node. */
export function computerOf(session: Session, nodes: readonly string[]): string | null | undefined {
  if (session.node) return session.node
  if (session.on_host || session.source === 'launched' || session.source === 'adopted') return null
  return session.machine && nodes.includes(session.machine) ? session.machine : undefined
}

/** The folder a session runs in, as a place to start another: its worktree or folder as it is. */
const folderOfSession = (s: Session) => s.git?.worktree ?? folderPath(s)

/** "New session here", on a session: its machine, its folder, and its project (set, or from git), which the
 *  new one joins (set to it only when it was set: `joins`); none for one whose project is only its folder's
 *  name (no project). Null where its
 *  computer cannot start one. Its folder is where its agent works now (`working_dir`, a folder inside the one
 *  it started in), offered with the one it started in; else that one alone. */
export function presetForSession(daemonId: string, session: Session, nodes: readonly string[]): NewSessionPreset | null {
  const node = computerOf(session, nodes)
  if (node === undefined) return null
  const project = projectOf(session)
  const started = folderOfSession(session)
  const now = workingFolderPath(session)?.replace(/\/+$/, '')
  const places: NewSessionPlace[] | null =
    now && now !== started.replace(/\/+$/, '')
      ? [
          { label: 'Where it works now', cwd: now },
          { label: 'Where it started', cwd: started },
        ]
      : null
  return { daemonId, node, cwd: places ? now! : started, ...joins(project, [session]), ...(places ? { places } : {}) }
}

/** The project a new session joins (none: no project), set on it only where one of `members` has it set. */
function joins(project: string | null | undefined, members: Session[]): Pick<NewSessionPreset, 'project' | 'setProject'> {
  if (!project) return {}
  return members.some((s) => s.project === project && !s.project_auto) ? { project, setProject: true } : { project }
}

/** The first of `entries` whose computer can start a session, with that computer. */
function startable(entries: SessionEntry[], nodes: readonly string[]) {
  for (const entry of entries) {
    const node = computerOf(entry.session, nodes)
    if (node !== undefined) return { entry, node }
  }
  return null
}

/** A new session in a listed folder: the machine of the sessions it holds, and the folder they share (a
 *  worktree's path, else the repository's main folder, else the folder itself). */
export function presetForFolder(entries: SessionEntry[], nodes: readonly string[], path?: string): NewSessionPreset | null {
  const found = startable(entries, nodes)
  if (!found) return null
  const s = found.entry.session
  return { daemonId: found.entry.daemon.id, node: found.node, cwd: path ?? s.git?.repo ?? s.project_anchor ?? folderPath(s) }
}

/** A new session on a listed device: its machine, in the machine's default folder. */
export function presetForDevice(entries: SessionEntry[], nodes: readonly string[]): NewSessionPreset | null {
  const found = startable(entries, nodes)
  return found ? { daemonId: found.entry.daemon.id, node: found.node, cwd: '' } : null
}

/** A new session in a project (or a folder, `team` false) of the list (grouped by project, across devices): on the computer most of
 *  its sessions that can start one run on, in its repository's main folder there (else its anchor, else
 *  the folder those sessions share most), in that team when the project is one. */
export function presetForProject(entries: SessionEntry[], nodes: readonly string[], project: string, team = true): NewSessionPreset | null {
  const able = entries.flatMap((entry) => {
    const node = computerOf(entry.session, nodes)
    return node === undefined ? [] : [{ entry, node, where: `${entry.daemon.id} ${node ?? ''}` }]
  })
  if (!able.length) return null
  const counts = new Map<string, number>()
  for (const a of able) counts.set(a.where, (counts.get(a.where) ?? 0) + 1)
  const where = [...counts].sort((x, y) => y[1] - x[1])[0]![0]
  const there = able.filter((a) => a.where === where)
  const folders = new Map<string, number>()
  for (const { entry } of there) {
    const s = entry.session
    const folder = s.git?.repo ?? s.project_anchor ?? folderPath(s)
    folders.set(folder, (folders.get(folder) ?? 0) + 1)
  }
  const cwd = [...folders].sort((x, y) => y[1] - x[1])[0]?.[0] ?? ''
  const members = entries.map((e) => e.session).filter((s) => s.project === project)
  return { daemonId: there[0]!.entry.daemon.id, node: there[0]!.node, cwd, ...(team && members.length ? joins(project, members) : {}) }
}

/** The project (or, as chips name it, the folder) a query is narrowed to: its own, or a chip's that holds only it. */
function projectIn({ project, chip }: SessionQuery): string | undefined {
  if (project) return project
  const only = chip?.projects.length === 1 && !chip.sessions.length && !chip.roles?.length ? chip.projects[0] : undefined
  return only === OTHER ? undefined : only
}

/** The listed sessions of the place a query is narrowed to, whatever else it asks (a view, an agent, words):
 *  none when it is narrowed to no project, folder or device. */
export function inScope(entries: SessionEntry[], query: SessionQuery): SessionEntry[] {
  const { group, device, folder, project, chip } = query
  return hasPlace(query) ? listed(entries, { view: 'all', group, device, folder, project, chip }) : []
}
const hasPlace = (query: SessionQuery) => Boolean(projectIn(query) || query.folder || query.device)
const listed = (entries: SessionEntry[], query: SessionQuery) => filterEntries(entries, query).filter((e) => !isAssistant(e.session))

/** A new session in the place the list is narrowed to (`entries`: `inScope`), and what that place is called: its
 *  project, else its folder, else its device, as that one's header would start it. Null where none can start. */
export function presetForScope(
  entries: SessionEntry[],
  nodes: readonly string[],
  query: SessionQuery,
): { name: string; preset: NewSessionPreset } | null {
  const named = (name: string, preset: NewSessionPreset | null) => preset && { name, preset }
  const project = projectIn(query)
  if (project) {
    const places = belongingsOf(entries)
    return named(
      project,
      presetForProject(
        entries,
        nodes,
        project,
        entries.some((e) => places(e).kind === 'project'),
      ),
    )
  }
  const { folder, device } = query
  if (!folder) return device ? named(device, presetForDevice(entries, nodes)) : null
  if (folder === UNKNOWN_FOLDER) return null
  const tree = entries.map((e) => worktreeOf(e.session)).find((w) => w?.label === folder)
  if (tree) return named(tree.name, presetForFolder(entries, nodes, tree.path))
  if (entries.some((e) => projectOf(e.session) === folder)) return named(folder, presetForProject(entries, nodes, folder))
  // The folder of its own sessions, else one that only holds other folders, as it is written (`~/projects`).
  const own = entries.filter((e) => homeOf(e.session) === folder)
  return named(folderName(folder), own.length ? presetForFolder(own, nodes) : presetForFolder(entries, nodes, folder))
}

/** What else a query chooses of a new session: its agent, its account, or that it runs without a terminal. */
const choicesIn = ({ agent, account, source }: SessionQuery) => ({
  agent,
  account: account === UNKNOWN_ACCOUNT ? undefined : account,
  headless: source === SOURCE_LABEL.headless,
})

/** The listed sessions a new one is modelled on: of the place, agent, account and headless source a query asks for;
 *  none when it asks for none of them. */
export function inFilter(entries: SessionEntry[], query: SessionQuery): SessionEntry[] {
  const { agent, account, headless } = choicesIn(query)
  if (!hasPlace(query) && !agent && !account && !headless) return []
  return listed(entries, { ...query, view: 'all', q: undefined, account, source: headless ? query.source : undefined })
}

/** A new session as the list is filtered (`entries`: `inFilter`), and the button's name, which says all it fills in.
 *  Null when that is nothing: a blank one. */
export function presetForFilter(
  entries: SessionEntry[],
  nodes: readonly string[],
  query: SessionQuery,
): { label: string; preset: NewSessionPreset } | null {
  const { agent, account, headless } = choicesIn(query)
  const place = hasPlace(query) ? presetForScope(entries, nodes, query) : null
  // An account is kept on a computer: without a place, one where it is used.
  const at = place?.preset ?? (account ? presetForDevice(entries, nodes) : null)
  // Modelled on a session of that computer: another one's account can have another id, or not be there.
  const there = at ? entries.filter((e) => e.daemon.id === at.daemonId && computerOf(e.session, nodes) === at.node) : entries
  const like = agent || account || headless ? there[0]?.session : undefined
  if (!place && !like) return null
  const as = like && at ? account : undefined
  const kind = like && [agent, headless && 'headless'].filter(Boolean).join(' ')
  return {
    label: `New ${kind ? `${kind} ` : ''}session${place ? ` in ${place.name}` : ''}${as ? ` as ${as}` : ''}`,
    preset: {
      ...(at ?? { daemonId: '', node: null, cwd: '' }),
      ...(like ? { runtime: like.runtime } : {}),
      ...(as && like?.account_id ? { account: like.account_id } : {}), // none: that computer's Default
      ...(like && headless ? { headless } : {}),
    },
  }
}
