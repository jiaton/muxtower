import type { Scene } from '../world'
import { HOME, ago, demoSession, prompt, reply } from './session'
import { talk } from './talk'
import { answered, claudeInput, claudeWelcome, said } from './terminal'

/** `?concierge`: the demo's concierge is on and runs, for a look at its settings. */
export const WITH_CONCIERGE = typeof location !== 'undefined' && new URLSearchParams(location.search).has('concierge')

const ASKED = 'Tell me when the release is out.'
const ANSWER = 'I look at the release every half hour.'

export const concierge = (): Scene => ({
  session: demoSession({ id: 'concierge', name: 'Concierge', cwd: HOME, role: 'concierge', last_message: ANSWER }),
  history: [...claudeWelcome('~'), ...said(ASKED), ...answered(ANSWER)],
  footer: claudeInput,
  items: [prompt(1, { text: ASKED, at: ago(30) }), reply(2, { text: ANSWER, at: ago(29) })],
  reply: talk('claude', 10),
})
