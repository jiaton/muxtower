import type { ConversationItem } from '@/lib/api/types'
import { teamGroup, teamSenders, type TeamGroup } from './team'

/** A run of tool calls: `items` its calls alone, `steps` its calls and the thoughts among them, in their order. */
export interface ToolsRow {
  kind: 'tools'
  items: ConversationItem[]
  steps: ConversationItem[]
}

/** What the conversation shows: items, runs of tool calls folded into one line, runs of team traffic
 *  folded into one row (`team.ts`), and the next step the agent offers (Claude desktop's box: replies to
 *  pick), last, while nobody has answered it. */
export type Row =
  { kind: 'item'; item: ConversationItem } | ToolsRow | { kind: 'next'; item: ConversationItem } | { kind: 'team'; group: TeamGroup }

/** Whether a row is a thought of the agent's: one quiet line, that parts nothing. */
export const isThought = (row: Row | undefined) => row?.kind === 'item' && row.item.kind === 'thinking'

/** Puts the thoughts at the end of `out` into the run of tool calls right before them, and returns that run; without
 *  one they stay as they are. */
function foldThoughts(out: Row[]): ToolsRow | undefined {
  const at = out.findLastIndex((row) => !isThought(row))
  const run = out[at]
  if (run?.kind !== 'tools') return undefined
  for (const row of out.splice(at + 1)) if (row.kind === 'item') run.steps.push(row.item)
  return run
}

/** An item as a row of its own, or a tool call in the run before it, with the thoughts between them. */
function addItem(out: Row[], item: ConversationItem) {
  const run = item.kind === 'tool' ? foldThoughts(out) : undefined
  if (run) {
    run.items.push(item)
    run.steps.push(item)
  } else out.push(item.kind === 'tool' ? { kind: 'tools', items: [item], steps: [item] } : { kind: 'item', item })
}

/** Prompts, replies and tool runs as rows, tool calls in a row folded together. */
function itemRows(items: ConversationItem[]): Row[] {
  const out: Row[] = []
  for (const item of items) addItem(out, item)
  return out
}

export function conversationRows(items: ConversationItem[]): Row[] {
  const out: Row[] = []
  let next: ConversationItem | undefined
  const senders = teamSenders(items)
  let run: ConversationItem[] = []
  const flush = (atEnd: boolean) => {
    if (!run.length) return
    const { group, last } = teamGroup(run, senders, atEnd, itemRows)
    if (group?.items.every((i) => i.kind === 'thinking')) out.push(...group.rows)
    else if (group) out.push({ kind: 'team', group })
    if (last) out.push({ kind: 'item', item: last })
    run = []
  }
  for (const item of items) {
    if (item.kind === 'next_step') next = item
    else if (item.kind === 'result') continue
    else if (senders.has(item.seq)) run.push(item)
    else {
      flush(false)
      addItem(out, item)
    }
  }
  flush(true)
  // Nothing after the last thoughts yet: they are the run's, which the next call goes on with.
  if (items.findLast((i) => i.kind !== 'next_step')?.kind !== 'result') {
    const end = out.at(-1)
    foldThoughts(end?.kind === 'team' ? end.group.rows : out)
  }
  if (next?.status === 'pending' && next.actions?.length) out.push({ kind: 'next', item: next })
  return out
}

/** The run of tool calls at the very end, which an agent at work is still at: a team group's too. */
export function lastRun(rows: Row[]): ToolsRow | undefined {
  const end = rows.findLast((row) => row.kind !== 'next')
  const last = end?.kind === 'team' ? end.group.rows.at(-1) : end
  return last?.kind === 'tools' ? last : undefined
}

/** A tool's name for people: MCP tools (`mcp__<server>__<tool>`) by their own name. */
export const toolName = (tool: ConversationItem) => (tool.tool_name ?? 'tool').replace(/^mcp__.+?__/, '').replaceAll('_', ' ')

const firstLine = (text: string | null | undefined, max = 60) => {
  const line = (text ?? '').split('\n')[0].trim()
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}
const baseName = (path: string | null | undefined) => (path ?? '').split('/').filter(Boolean).pop() ?? ''

/** What a kind of tool call does, as a verb phrase for one call (with its target) and for several. */
interface Activity {
  one: (tool: ConversationItem) => string
  many: (n: number) => string
}
export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`
const ACTIVITIES: Record<string, Activity> = {
  command: { one: (t) => `Ran ${firstLine(t.text)}`, many: (n) => `ran ${plural(n, 'command')}` },
  read: { one: (t) => `Read ${baseName(t.text)}`, many: (n) => `read ${plural(n, 'file')}` },
  edit: { one: (t) => `Edited ${baseName(t.text)}`, many: (n) => `edited ${plural(n, 'file')}` },
  search: { one: (t) => `Searched for ${firstLine(t.text, 40)}`, many: (n) => `searched ${plural(n, 'time')}` },
  web: { one: (t) => `Searched the web for ${firstLine(t.text, 40)}`, many: (n) => `searched the web ${plural(n, 'time')}` },
  fetch: { one: (t) => `Fetched ${firstLine(t.text, 50)}`, many: (n) => `fetched ${plural(n, 'page')}` },
  agent: { one: (t) => `Ran an agent: ${firstLine(t.text, 50)}`, many: (n) => `ran ${plural(n, 'agent')}` },
  plan: { one: () => 'Updated the plan', many: () => 'updated the plan' },
}
const KIND_OF: Record<string, keyof typeof ACTIVITIES> = {
  Bash: 'command',
  PowerShell: 'command',
  BashOutput: 'command',
  Read: 'read',
  NotebookRead: 'read',
  Edit: 'edit',
  MultiEdit: 'edit',
  Write: 'edit',
  NotebookEdit: 'edit',
  Grep: 'search',
  Glob: 'search',
  LS: 'search',
  WebSearch: 'web',
  WebFetch: 'fetch',
  Task: 'agent',
  Agent: 'agent',
  TodoWrite: 'plan',
  // Codex
  exec_command: 'command',
  shell: 'command',
  local_shell: 'command',
  write_stdin: 'command',
  apply_patch: 'edit',
  view_image: 'read',
  web_search: 'web',
  update_plan: 'plan',
  spawn_agent: 'agent',
  // Antigravity
  run_command: 'command',
  view_file: 'read',
  replace_file_content: 'edit',
  multi_replace_file_content: 'edit',
  grep_search: 'search',
  find_by_name: 'search',
  list_dir: 'search',
  search_web: 'web',
  read_url_content: 'fetch',
  invoke_subagent: 'agent',
}
const activityOf = (tool: ConversationItem): Activity => {
  const kind = KIND_OF[tool.tool_name ?? ''] ?? (/plan/i.test(tool.tool_name ?? '') ? 'plan' : undefined)
  if (kind) return ACTIVITIES[kind]
  const name = toolName(tool)
  return { one: () => `Used ${name}`, many: (n) => (n === 1 ? `used ${name}` : `used ${name} ${n} times`) }
}

/** One line for a run of tool calls, like "Ran 4 commands, read 2 files": a single call is told by its
 *  own description when the agent gave one, else by what it did to what. Failures are counted apart. */
export function toolRunSummary(tools: ConversationItem[]): { text: string; failed: number; running: boolean } {
  const failed = tools.filter((t) => t.status === 'error').length
  const running = tools.some((t) => t.status === 'running')
  if (tools.length === 1) {
    const [tool] = tools
    // One that does not say what it did it to is only named ("Used find by name").
    const told = tool.text || activityOf(tool) === ACTIVITIES.plan
    return { text: tool.description ?? (told ? activityOf(tool).one(tool) : `Used ${toolName(tool)}`), failed, running }
  }
  const counts = new Map<string, { activity: Activity; n: number }>()
  for (const tool of tools) {
    const activity = activityOf(tool)
    const key = activity.many(2) // one entry per activity, in the order they first ran
    const entry = counts.get(key) ?? { activity, n: 0 }
    entry.n += 1
    counts.set(key, entry)
  }
  const text = [...counts.values()].map(({ activity, n }) => activity.many(n)).join(', ')
  return { text: text.charAt(0).toUpperCase() + text.slice(1), failed, running }
}
