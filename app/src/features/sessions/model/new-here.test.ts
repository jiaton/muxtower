import { shortenHome } from '@/lib/folder-paths'
import { describe, expect, it } from 'vitest'
import type { Session } from '@/lib/api/types'
import { type SessionEntry } from './facets'
import { facetsOf, folderSuggestions } from './counts'
import {
  computerOf,
  inFilter,
  inScope,
  presetForDevice,
  presetForFilter,
  presetForFolder,
  presetForProject,
  presetForScope,
  presetForSession,
} from './new-here'

const daemon = { id: 'd1', name: 'nas' } as never
const NODES = ['mac']
/** Sessions as the hub lists them: its own terminals, a node's, Remote Control on either, a cloud one. */
const hub = (over: Partial<Session> = {}) =>
  ({ id: 'abc', name: 's', source: 'launched', machine: 'nas', on_host: true, node: null, cwd: '/home/me/code/shop', ...over }) as Session
const nodeTmux = (over: Partial<Session> = {}) => hub({ id: 'mac~def', machine: 'mac', node: 'mac', cwd: '/Users/me/code/app', ...over })
const rcOnMac = (over: Partial<Session> = {}) =>
  hub({ id: 'cse_01MAC', source: 'remote_control', machine: 'mac', on_host: false, cwd: '/Users/me/code/app', ...over })
const rcOnHub = () => hub({ id: 'cse_01NAS', source: 'remote_control', on_host: true })
const cloud = () => hub({ id: 'cse_01CLOUD', source: 'remote_control', machine: null, on_host: false, cwd: '/workspace' })
const entry = (s: Session): SessionEntry => ({ key: `d1/${s.id}`, daemon, session: s }) as SessionEntry

describe('the computer a new session starts on', () => {
  it('is where the list groups the session: the hub, a node, or nowhere', () => {
    expect(computerOf(hub(), NODES)).toBeNull()
    expect(computerOf(nodeTmux(), NODES)).toBe('mac')
    expect(computerOf(rcOnMac(), NODES)).toBe('mac') // no `~` in its id, still on the Mac
    expect(computerOf(rcOnHub(), NODES)).toBeNull()
    expect(computerOf(cloud(), NODES)).toBeUndefined()
    expect(computerOf(rcOnMac(), [])).toBeUndefined() // the Mac not connected: not the hub instead
  })
})

describe('presets for a new session', () => {
  it('a Mac folder holding only Remote Control sessions: on the Mac, in that folder', () => {
    expect(presetForFolder([entry(rcOnMac())], NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '/Users/me/code/app' })
  })
  it('a mixed folder (a cloud session first): the first that can start, on its computer', () => {
    expect(presetForFolder([entry(cloud()), entry(nodeTmux())], NODES)).toMatchObject({ node: 'mac' })
    expect(presetForFolder([entry(cloud())], NODES)).toBeNull()
  })
  it('a hub folder: the hub; its repository, or a worktree path given', () => {
    const s = hub({ cwd: '/code/shop/api', git: { repo: '/code/shop', worktree: '/code/shop' } as Session['git'] })
    expect(presetForFolder([entry(s)], NODES)).toEqual({ daemonId: 'd1', node: null, cwd: '/code/shop' })
    expect(presetForFolder([entry(s)], NODES, '/w/feature')?.cwd).toBe('/w/feature')
  })
  it('a node session and a device: its node, the default folder for a device', () => {
    expect(presetForSession('d1', nodeTmux(), NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '/Users/me/code/app' })
    expect(presetForDevice([entry(rcOnMac())], NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '' })
  })
  it('"New session here" on a Remote Control session on the Mac: the Mac, its folder, its team', () => {
    expect(presetForSession('d1', rcOnMac({ project: 'acme/app', project_auto: false }), NODES)).toEqual({
      daemonId: 'd1',
      node: 'mac',
      cwd: '/Users/me/code/app',
      project: 'acme/app',
      setProject: true,
    })
    expect(presetForSession('d1', cloud(), NODES)).toBeNull()
  })
  it("takes the session's project, set or from git, but never a folder's name", () => {
    expect(presetForSession('d1', hub({ project: 'acme/shop', project_source: 'git remote' }), NODES)?.project).toBe('acme/shop')
    expect(presetForSession('d1', hub({ project: 'Shop', project_source: 'set' }), NODES)?.project).toBe('Shop')
    expect(presetForSession('d1', hub({ project: 'shop', project_source: 'folder' }), NODES)).not.toHaveProperty('project')
  })
  it('sets the new session to a project only where it was set; one worked out, it works out itself', () => {
    const fromGit = hub({ project: 'acme/shop', project_source: 'git remote', project_auto: true })
    expect(presetForSession('d1', fromGit, NODES)).toMatchObject({ project: 'acme/shop' })
    expect(presetForSession('d1', fromGit, NODES)).not.toHaveProperty('setProject')
    const folder = hub({ project: 'notes', project_source: 'folder', project_auto: true })
    expect(presetForSession('d1', folder, NODES)).not.toHaveProperty('setProject')
    const set = hub({ project: 'Launch', project_source: 'set', project_auto: false })
    expect(presetForSession('d1', set, NODES)).toMatchObject({ project: 'Launch', setProject: true })
    // A project's group: set when one of its sessions has it set, else each works out its own.
    const auto = [entry(hub({ id: 'a', project: 'acme/shop', project_source: 'git remote', project_auto: true }))]
    expect(presetForProject(auto, NODES, 'acme/shop')).toMatchObject({ project: 'acme/shop' })
    expect(presetForProject(auto, NODES, 'acme/shop')).not.toHaveProperty('setProject')
    const mixed = [...auto, entry(hub({ id: 'b', project: 'acme/shop', project_source: 'set', project_auto: false }))]
    expect(presetForProject(mixed, NODES, 'acme/shop')).toMatchObject({ project: 'acme/shop', setProject: true })
  })
  it('in a git worktree: the worktree, not the main folder', () => {
    const s = hub({ cwd: '/w/feature/src', git: { repo: '/code/shop', worktree: '/w/feature' } as Session['git'] })
    expect(presetForSession('d1', s, NODES)?.cwd).toBe('/w/feature')
  })
  it('where its agent works now, inside where it started: that first, then the start; equal: just the one', () => {
    const deeper = nodeTmux({ cwd: '/Users/me/workspace', working_dir: '/Users/me/workspace/launch-plan' })
    expect(presetForSession('d1', deeper, NODES)).toEqual({
      daemonId: 'd1',
      node: 'mac',
      cwd: '/Users/me/workspace/launch-plan',
      places: [
        { label: 'Where it works now', cwd: '/Users/me/workspace/launch-plan' },
        { label: 'Where it started', cwd: '/Users/me/workspace' },
      ],
    })
    const same = nodeTmux({ cwd: '/Users/me/workspace', working_dir: '/Users/me/workspace/' })
    expect(presetForSession('d1', same, NODES)).toEqual({ daemonId: 'd1', node: 'mac', cwd: '/Users/me/workspace' })
    expect(presetForSession('d1', nodeTmux({ working_dir: null }), NODES)).not.toHaveProperty('places')
  })
})

it('uses the logical project path and combines suggestions for both cwd spellings', () => {
  const root = '/home/dev/projects/shop'
  const git = { repo: root, worktree: root } as Session['git']
  const logical = hub({ cwd: root, git })
  const physical = hub({ id: 'physical', cwd: '/storage/shop', folder_cwd: root, git })
  const entries = [entry(physical), entry(logical)]
  const preset = presetForProject(entries, NODES, 'shop')
  expect(preset?.cwd).toBe(root)
  expect(shortenHome(preset!.cwd, '/home/dev')).toBe('~/projects/shop')
  expect(shortenHome(preset!.cwd, '/home/de')).toBe(root)
  expect(shortenHome(preset!.cwd, null)).toBe(root)
  expect(folderSuggestions(entries, 'd1', null, '/home/dev')).toMatchObject([{ label: '~/projects/shop', count: 2 }])
  expect(folderSuggestions(entries, 'd1', null, null)).toMatchObject([{ label: root, count: 2 }])
  const withoutGit = entries.map((e) => ({ ...e, session: { ...e.session, git: null } }))
  expect(facetsOf(withoutGit).devices[0]?.folders).toMatchObject([{ label: '~/projects/shop', count: 2 }])
  const working = { ...physical, working_dir: '/storage/shop/docs' }
  expect(presetForSession('d1', working, NODES)?.cwd).toBe(`${root}/docs`)
})

describe('a new session where the list is narrowed to', () => {
  const git = (repo: string, worktree = repo, branch = 'main') => ({ repo, worktree, branch }) as Session['git']
  const all = [
    hub({ id: 'a', project: 'acme/shop', project_auto: true, project_source: 'git remote', cwd: '/home/me/code/shop', git: git('/home/me/code/shop') }),
    hub({
      id: 'b', project: 'acme/shop', project_auto: true, project_source: 'git remote', cwd: '/home/me/trees/cart',
      git: git('/home/me/code/shop', '/home/me/trees/cart', 'cart'),
    }),
    nodeTmux({ id: 'mac~c', project: 'acme/app', project_auto: false, project_source: 'set', cwd: '/Users/me/code/app' }),
    hub({ id: 'd', cwd: '/home/me/notes/ideas', project: null }),
    cloud(),
    hub({ id: 'e', cwd: '/home/me/old', project: null, listing: 'archived' }),
  ].map(entry) // prettier-ignore
  const scope = (query: Partial<Parameters<typeof inScope>[1]>) => {
    const narrowed = { view: 'all', group: 'project', ...query } as const
    return presetForScope(inScope(all, narrowed), NODES, narrowed)
  }

  it('a project, by its filter or a chip of only it: as its header\'s "+"', () => {
    const shop = { name: 'acme/shop', preset: { daemonId: 'd1', node: null, cwd: '/home/me/code/shop', project: 'acme/shop' } }
    expect(scope({ project: 'acme/shop' })).toEqual(shop)
    expect(scope({ chip: { projects: ['acme/shop'], sessions: [] } })).toEqual(shop)
    expect(scope({ project: 'acme/app' })?.preset).toMatchObject({ node: 'mac', project: 'acme/app', setProject: true })
    expect(scope({ chip: { projects: ['ideas'], sessions: [] } })).toEqual({
      name: 'ideas', preset: { daemonId: 'd1', node: null, cwd: '/home/me/notes/ideas' },
    }) // prettier-ignore
  })

  it('a chip of more than one project, of sessions, of roles, or Other: none', () => {
    for (const chip of [
      { projects: ['acme/shop', 'acme/app'], sessions: [] },
      { projects: ['acme/shop'], sessions: ['d'] },
      { projects: ['acme/shop'], sessions: [], roles: ['pm'] },
      { projects: [':other'], sessions: [] },
    ])
      expect(scope({ chip })).toBeNull()
  })

  it('a folder of a device: the project, the worktree, the folder, or one that only holds others', () => {
    const device = 'nas'
    expect(scope({ device, folder: 'acme/shop' })).toMatchObject({
      name: 'acme/shop', preset: { cwd: '/home/me/code/shop', project: 'acme/shop' },
    }) // prettier-ignore
    expect(scope({ device, folder: '~/trees/cart' })).toMatchObject({ name: 'cart', preset: { cwd: '/home/me/trees/cart' } })
    expect(scope({ device, folder: '~/notes/ideas' })).toMatchObject({ name: 'ideas', preset: { cwd: '/home/me/notes/ideas' } })
    expect(scope({ device, folder: '~/notes' })).toMatchObject({ name: 'notes', preset: { node: null, cwd: '~/notes' } })
  })

  it('a device: its default folder; where nothing can start, or nothing narrows it to a place: none', () => {
    expect(scope({ device: 'mac' })).toEqual({ name: 'mac', preset: { daemonId: 'd1', node: 'mac', cwd: '' } })
    expect(presetForScope([entry(cloud())], NODES, { view: 'all', group: 'project', device: 'nas' })).toBeNull()
    expect(scope({ project: 'gone' })).toBeNull()
    expect(scope({ device: 'nas', folder: '~/old' })).toBeNull() // archived
    expect(scope({})).toBeNull()
    expect(scope({ agent: 'Claude Code', account: 'work', source: 'Headless', q: 'shop' })).toBeNull()
  })
})

describe('a new session as the list is filtered (its header\'s "+")', () => {
  const codex = { runtime: 'codex', runtime_label: 'Codex' }
  const all = [
    hub({ id: 'a', runtime: 'claude-code', runtime_label: 'Claude Code', project: 'acme/shop', project_auto: true, project_anchor: '/home/me/code/shop' }),
    nodeTmux({ id: 'mac~b', ...codex, project: null, account: 'Work', account_id: 'work' }),
    nodeTmux({ id: 'mac~c', ...codex, project: null, source: 'codex', capabilities: { headless: true } as Session['capabilities'] }),
  ].map(entry) // prettier-ignore
  const filter = (query: Partial<Parameters<typeof inScope>[1]>) => {
    const narrowed = { view: 'all', group: 'project', ...query } as const
    return presetForFilter(inFilter(all, narrowed), NODES, narrowed)
  }

  it('a place: there, and the name says so', () => {
    expect(filter({ project: 'acme/shop' })).toEqual({
      label: 'New session in acme/shop',
      preset: { daemonId: 'd1', node: null, cwd: '/home/me/code/shop', project: 'acme/shop' },
    })
  })
  it('an agent, or without a terminal: that one chosen, wherever', () => {
    expect(filter({ agent: 'Codex' })).toEqual({
      label: 'New Codex session', preset: { daemonId: '', node: null, cwd: '', runtime: 'codex' },
    }) // prettier-ignore
    expect(filter({ source: 'Headless' })).toEqual({
      label: 'New headless session', preset: { daemonId: '', node: null, cwd: '', runtime: 'codex', headless: true },
    }) // prettier-ignore
  })
  it('an account: with its agent, on a computer that has it', () => {
    expect(filter({ account: 'Work' })).toEqual({
      label: 'New session as Work', preset: { daemonId: 'd1', node: 'mac', cwd: '', runtime: 'codex', account: 'work' },
    }) // prettier-ignore
  })
  it('an account in a place: as the computer the new session starts on knows it, not another one', () => {
    const email = 'me@example.com'
    const shop = { runtime: 'claude-code', project: 'acme/shop', project_auto: true, account: email }
    const onHub = hub({ id: 'h', ...shop })
    const onMac = (id: string, account_id: string | null) => nodeTmux({ id: `mac~${id}`, ...shop, ...codex, account_id })
    const query = { view: 'all', group: 'project', project: 'acme/shop', account: email } as const
    const preset = (sessions: Session[]) => presetForFilter(inFilter(sessions.map(entry), query), NODES, query)
    expect(preset([onHub, onMac('x', 'work'), onMac('y', 'work')])).toMatchObject({
      label: `New session in acme/shop as ${email}`,
      preset: { node: 'mac', runtime: 'codex', account: 'work' },
    })
    // Signed in there without a named account: that computer's Default.
    const plain = preset([hub({ id: 'h', ...shop, account_id: 'home' }), onMac('x', null), onMac('y', null)])
    expect(plain?.preset).toMatchObject({ node: 'mac', runtime: 'codex' })
    expect(plain?.preset).not.toHaveProperty('account')
  })
  it('both: both', () => {
    expect(filter({ device: 'mac', agent: 'Codex' })).toEqual({
      label: 'New Codex session in mac', preset: { daemonId: 'd1', node: 'mac', cwd: '', runtime: 'codex' },
    }) // prettier-ignore
  })
  it('only a view, words or another source, or nothing there: none', () => {
    for (const query of [{}, { view: 'needs' as const }, { q: 'shop' }, { source: 'tmux' }, { agent: 'Gone' }, { project: 'gone' }])
      expect(filter(query)).toBeNull()
  })
})
