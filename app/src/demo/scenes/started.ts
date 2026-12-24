import { folderPath } from '@/features/sessions/model/facets'
import type { Session } from '@/lib/api/types'
import type { Scene } from '../world'
import { DEMO_DAEMON, HOME, NODE, demoSession } from './session'
import { talk } from './talk'
import { claudeInput, claudeWelcome, codexInput, codexWelcome } from './terminal'

/** Each machine's home and default folder, as `GET /v1/me` and `GET /v1/nodes` give them. */
const HOMES: Record<string, string> = { [DEMO_DAEMON.name]: HOME, [NODE]: '/Users/dev' }
export const DEFAULT_FOLDER: Record<string, string> = { [DEMO_DAEMON.name]: `${HOME}/code`, [NODE]: '/Users/dev/code' }

const STARTS = {
  'claude-code': { runtime: 'claude-code', welcome: claudeWelcome, footer: claudeInput, reply: () => talk('claude', 1) },
  codex: { runtime: 'codex', welcome: codexWelcome, footer: codexInput, reply: () => talk('codex', 1) },
}
const byRuntime = new Map(Object.entries(STARTS))

/** What a reader asks for when starting a session (`POST /v1/sessions`). */
export interface Start {
  runtime: string
  cwd?: string | null
  name?: string | null
  node?: string | null
  prompt?: string | null
}

/** Folders each machine has under its home that no session works in. */
const QUIET = ['code/playground', 'notes/meetings', 'notes/reading']

function placeOf(start: Pick<Start, 'cwd' | 'node'>) {
  const machine = start.node || DEMO_DAEMON.name
  const home = HOMES[machine] ?? HOME
  const asked = start.cwd?.trim().replace(/\/+$/, '') || DEFAULT_FOLDER[machine] || `${home}/code`
  return { machine, home, cwd: asked === '~' ? home : asked.replace(/^~\//, `${home}/`) }
}

const foldersOn = (machine: string, sessions: Session[]) => [
  ...sessions.filter((s) => (s.node ?? DEMO_DAEMON.name) === machine).map((s) => folderPath(s) ?? ''),
  ...QUIET.map((folder) => `${HOMES[machine] ?? HOME}/${folder}`),
]

/** The folder asked for, when that machine has none: under its home, and neither one a session works in nor above
 *  one. Else null. */
export function missingFolder(start: Pick<Start, 'cwd' | 'node'>, others: Session[]): string | null {
  const { machine, home, cwd } = placeOf(start)
  if (!cwd.startsWith(`${home}/`) || cwd === DEFAULT_FOLDER[machine]) return null
  const there = foldersOn(machine, others).some((folder) => `${folder}/`.startsWith(`${cwd}/`))
  return there ? null : cwd
}

/** The folders on that machine matching a path being typed (`POST /v1/folders`): those its sessions are in, a
 *  few more, and all above them. */
export function foldersThere(typed: string, node: string | null, others: Session[]): string[] {
  const { machine, home } = placeOf({ node })
  const path = typed.replace(/^~(?=\/|$)/, home) + (typed === '~' ? '/' : '')
  const parent = path.slice(0, path.lastIndexOf('/') + 1)
  const start = path.slice(parent.length).toLowerCase()
  if (!parent.startsWith('/')) return []
  const below = foldersOn(machine, others).filter((folder) => folder.startsWith(parent))
  const names = below.map((folder) => folder.slice(parent.length).split('/')[0]!)
  const shown = names.filter((n) => n && n.toLowerCase().startsWith(start) && (start.startsWith('.') || !n.startsWith('.')))
  return [...new Set(shown)].sort().map((n) => parent + n)
}

/** A session the reader started: a fresh agent in its folder, on the machine asked for. It joins the
 *  project of a session already in that folder, and answers as every demo session does. `others` are the
 *  sessions there are; `n` makes its id unique. */
export function startedScene(start: Start, others: Session[], n: number): Scene {
  const { machine, home, cwd } = placeOf(start)
  const scene = byRuntime.get(start.runtime) ?? STARTS['claude-code']
  const shown = cwd.startsWith(home) ? `~${cwd.slice(home.length)}` : cwd
  const near = others.find((s) => folderPath(s) === cwd && (s.node ?? DEMO_DAEMON.name) === machine && s.project)
  const id = start.node ? `${start.node}~new-${n}` : `new-${n}`
  const now = new Date().toISOString()
  return {
    session: demoSession({
      id,
      name: start.name?.trim() || cwd.split('/').filter(Boolean).at(-1) || 'session',
      cwd,
      runtime: scene.runtime,
      machine,
      node: start.node || null,
      tmux_session: `mxt-new-${n}`,
      ...(near
        ? {
            project: near.project,
            project_auto: near.project_auto,
            project_source: near.project_source,
            project_anchor: near.project_anchor,
            git: near.git,
          }
        : {}),
      created_at: now,
      updated_at: now,
    }),
    history: scene.welcome(shown),
    footer: scene.footer,
    items: [],
    reply: scene.reply(),
  }
}
