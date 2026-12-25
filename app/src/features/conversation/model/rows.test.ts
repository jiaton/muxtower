import { describe, expect, it } from 'vitest'
import type { ConversationItem } from '@/lib/api/types'
import { conversationRows, toolName, toolRunSummary } from './rows'

let seq = 0
const tool = (tool_name: string, text: string, extra: Partial<ConversationItem> = {}): ConversationItem => ({
  seq: ++seq,
  kind: 'tool',
  tool_name,
  text,
  status: 'done',
  ...extra,
})
const reply = (text: string): ConversationItem => ({ seq: ++seq, kind: 'reply', text })

describe('conversationRows', () => {
  it('folds runs of tool calls between prose, and leaves out turn ends', () => {
    const rows = conversationRows([reply('a'), tool('Bash', 'ls'), tool('Read', '/x'), reply('b'), { seq: ++seq, kind: 'result' }])
    expect(rows.map((r) => (r.kind === 'tools' ? r.items.length : 'item' in r ? r.item.text : r.kind))).toEqual(['a', 2, 'b'])
  })
})

describe('thoughts', () => {
  const thought = (text: string): ConversationItem => ({ seq: ++seq, kind: 'thinking', text, thought: `t${seq}` })
  const drawn = (items: ConversationItem[]) =>
    conversationRows(items).map((r) => (r.kind === 'tools' || r.kind === 'team' ? r.kind : r.item.text))

  /** A run's calls and thoughts as they are listed when it is open; any other row by its text. */
  const steps = (items: ConversationItem[]) =>
    conversationRows(items).map((r) => (r.kind === 'tools' ? r.steps.map((i) => i.text) : r.kind === 'team' ? r.kind : r.item.text))

  it('between the calls of one run fold into it, in their order; one before it or after it keeps its own line', () => {
    const items = [
      thought('first'),
      tool('Bash', 'ls'),
      thought('second'),
      thought('third'),
      tool('Read', '/x'),
      thought('last'),
      reply('done'),
    ]
    expect(steps(items)).toEqual(['first', ['ls', 'second', 'third', '/x'], 'last', 'done'])
    const run = conversationRows(items).find((r) => r.kind === 'tools')
    expect(run?.kind === 'tools' && run.items.map((i) => i.text)).toEqual(['ls', '/x']) // the calls alone
  })

  it('next to a reply never fold, whichever side of it they are on', () => {
    const items = [tool('Bash', 'ls'), thought('before'), reply('one'), thought('after'), tool('Read', '/x'), reply('two')]
    expect(steps(items)).toEqual([['ls'], 'before', 'one', 'after', ['/x'], 'two'])
  })

  it('after the last call fold into its run while nothing has come after them', () => {
    const run = [tool('Bash', 'ls'), thought('so'), thought('then')]
    expect(steps(run)).toEqual([['ls', 'so', 'then']])
    expect(steps([...run, tool('Read', '/x')])).toEqual([['ls', 'so', 'then', '/x']])
    expect(steps([...run, { seq: ++seq, kind: 'result' }])).toEqual([['ls'], 'so', 'then'])
    expect(steps([reply('hello'), thought('alone')])).toEqual(['hello', 'alone'])
  })

  it('leave prose between two runs parting them', () => {
    expect(drawn([tool('Bash', 'a'), reply('so'), thought('hm'), tool('Bash', 'b')])).toEqual(['tools', 'so', 'hm', 'tools'])
  })

  it('fold with the team turn they are of, but are no group by themselves', () => {
    const task: ConversationItem = {
      seq: ++seq,
      kind: 'prompt',
      text: 'x',
      team: { name: 'docs', kind: 'teammate', via: 'task', body_at: 0 },
    }
    const turn = [task, thought('hm'), tool('Bash', 'ls'), reply('done')]
    expect(drawn(turn)).toEqual(['team', 'done'])
    const asked: ConversationItem = { seq: ++seq, kind: 'approval', text: 'rm', status: 'allowed' }
    expect(drawn([...turn, asked, thought('so'), reply('ok')])).toEqual(['team', 'done', 'rm', 'so', 'ok'])
    const inside = (items: ConversationItem[]) => {
      const [row] = conversationRows(items)
      return row?.kind === 'team' && row.group.rows.map((r) => (r.kind === 'tools' ? r.steps.length : 'item' in r && r.item.text))
    }
    const going = [task, tool('Bash', 'ls'), thought('a'), tool('Bash', 'pwd'), thought('b')]
    expect(inside(going)).toEqual(['x', 4]) // still going on
    expect(inside([...going, reply('done')])).toEqual(['x', 3, 'b'])
  })
})

describe('the next step the agent offers', () => {
  const step = (status: ConversationItem['status']): ConversationItem => ({
    seq: ++seq, kind: 'next_step', text: 'Read it.', ask: 'Start?', status, actions: [{ label: 'Start', message: 'Go.' }],
  }) // prettier-ignore

  it('comes last, after the closing reply, while nobody has answered it', () => {
    const rows = conversationRows([step('pending'), reply('Done reading.')])
    expect(rows.map((r) => r.kind)).toEqual(['item', 'next'])
  })

  it('goes once the owner wrote', () => {
    expect(conversationRows([step('answered'), reply('a')]).map((r) => r.kind)).toEqual(['item'])
  })
})

describe('toolRunSummary', () => {
  it("tells a single call by the agent's own description", () => {
    expect(toolRunSummary([tool('Bash', 'make check', { description: 'Run all checks' })]).text).toBe('Run all checks')
  })

  it('else by what it did to what', () => {
    expect(toolRunSummary([tool('Read', '/home/u/app/src/main.tsx')]).text).toBe('Read main.tsx')
    expect(toolRunSummary([tool('Bash', 'git status\ngit log')]).text).toBe('Ran git status')
  })

  it('counts several calls by kind, in the order they ran, and failures apart', () => {
    const summary = toolRunSummary([
      tool('Bash', 'a', { status: 'error' }),
      tool('Read', '/a'),
      tool('Bash', 'b'),
      tool('Edit', '/b'),
      tool('Bash', 'c', { status: 'error' }),
      tool('Bash', 'd'),
    ])
    expect(summary).toEqual({ text: 'Ran 4 commands, read 1 file, edited 1 file', failed: 2, running: false })
  })

  it('names MCP and other tools by their own name', () => {
    expect(toolName(tool('mcp__ccd_turn__wrap_up', '{}'))).toBe('wrap up')
    expect(toolRunSummary([tool('mcp__ccd_turn__update_plan', '{}'), tool('mcp__ccd_turn__wrap_up', '{}')]).text).toBe(
      'Updated the plan, used wrap up',
    )
  })

  it('says when a call is still running', () => {
    expect(toolRunSummary([tool('Bash', 'sleep 9', { status: 'running' })]).running).toBe(true)
  })
})

describe('Codex tool runs', () => {
  it('counts Codex tools like their Claude Code kin', () => {
    const run = [tool('exec_command', 'pytest -q'), tool('exec_command', 'ls'), tool('apply_patch', 'a.py'), tool('update_plan', '…')]
    expect(toolRunSummary(run).text).toBe('Ran 2 commands, edited 1 file, updated the plan')
  })
})

describe('Antigravity tool runs', () => {
  it('counts its tools like their Claude Code kin', () => {
    const run = [
      tool('run_command', 'npm test'),
      tool('run_command', 'ls'),
      tool('view_file', '/work/a.ts'),
      tool('multi_replace_file_content', '/work/a.ts'),
      tool('grep_search', 'total'),
      tool('list_dir', ''),
    ]
    expect(toolRunSummary(run).text).toBe('Ran 2 commands, read 1 file, edited 1 file, searched 2 times')
    expect(toolRunSummary([tool('run_command', 'npm test')]).text).toBe('Ran npm test')
  })

  it('names a call that says nothing of what it did', () => {
    expect(toolRunSummary([tool('find_by_name', '')]).text).toBe('Used find by name')
    expect(toolRunSummary([tool('TodoWrite', '')]).text).toBe('Updated the plan')
  })
})
