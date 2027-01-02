import type { Session } from '@/lib/api/types'
import type { Scene, World } from '../world'
import { HOME, ago, demoSession, prompt, reply } from './session'
import { talk } from './talk'
import { answered, claudeInput, claudeWelcome, said } from './terminal'

/** `?concierge`: the demo's concierge is on and runs, for a look at its settings. */
export const WITH_CONCIERGE = typeof location !== 'undefined' && new URLSearchParams(location.search).has('concierge')

const ASKED = 'Tell me when the release is out.'
const ANSWER = 'I look at the release every half hour.'

/** Never archived, as the hub has it: it is restarted. */
const session = (fields: Partial<Session>) => {
  const made = demoSession({ id: 'concierge', name: 'Concierge', cwd: HOME, role: 'concierge', ...fields })
  return { ...made, capabilities: { ...made.capabilities, archive: false } }
}

export const concierge = (): Scene => ({
  session: session({ last_message: ANSWER }),
  history: [...claudeWelcome('~'), ...said(ASKED), ...answered(ANSWER)],
  footer: claudeInput,
  items: [prompt(1, { text: ASKED, at: ago(30) }), reply(2, { text: ANSWER, at: ago(29) })],
  reply: talk('claude', 10),
})

const AGAIN = 'Restarted by muxtower for you; my earlier conversation is under Archived.'

/** Another in place of `old`, which is archived: a new conversation, under what the owner set on the one before. Its id. */
export function restartConcierge(world: World, old: Session): string {
  const id = `concierge-${world.sessions().filter((s) => s.id.startsWith('concierge')).length + 1}`
  const now = new Date().toISOString()
  const { name, hidden, pinned, notify, auto_read, team_role, team_note, project, project_auto } = old
  const kept = { name, hidden, pinned, notify, auto_read, team_role, team_note, project, project_auto }
  world.add({
    ...concierge(),
    session: session({ id, ...kept, last_message: AGAIN, created_at: now, updated_at: now }),
    history: [...claudeWelcome('~'), ...answered(AGAIN)],
    items: [reply(1, { text: AGAIN, at: now })],
  })
  world.mark(old.id, { role: null, archived_at: now })
  return id
}
