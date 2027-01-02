import type { Ref } from 'react'
import { CornerDownLeft, MessageSquare } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { NeedsYouLine, PromptSheet, PromptSheetBody } from '@/components/ui/prompt-sheet'
import { StatusIcon } from '@/components/ui/status-icon'
import { DIALOG_KIND, dialogReason, errorWords, STATE_LABEL } from '@/lib/agent-state'
import type { Continues, PendingAction, Session } from '@/lib/api/types'
import { cardOf, continuesOf, markState } from '@/lib/continues'
import { useControlSize } from '@/lib/use-control-size'
import { PROMPT_SHEET_ATTR } from '../hooks/use-pick-by-number'
import { PendingActionCard } from './pending-action-card'
import { RefusalNote } from './refusal-note'

/** What a prompt asks, in a few words, for its "Needs you" line (cut there, never wrapped). `continues`: its session's. */
export function promptTitle(pending: PendingAction, agent?: string, continues?: Continues | null): string {
  const card = pending.state === 'error' && continues ? cardOf(continues, 0, false) : null // its title names no time, and no terminal
  if (card) return card.title
  if (pending.state === 'error') return errorWords(pending).title
  const questions = pending.questions ?? []
  if (questions.length > 1) return `${questions.length} questions`
  if (questions.length === 1) return questions[0]!.header || 'A question'
  if (pending.kind === 'peer_message') return `Message from ${pending.sender ?? 'another session'}`
  if (pending.kind === DIALOG_KIND) return dialogReason(agent)
  if (pending.takes_text) return pending.login ? 'A code to type' : 'An answer to type'
  if (pending.state === 'needs_trust') return STATE_LABEL.needs_trust
  return pending.tool_name ? `Allow ${pending.tool_name}?` : 'A choice to make'
}

/** The same for the session's row in a list, where what is asked stands under it. */
export const rowTitle = (pending: PendingAction, agent?: string) =>
  pending.state === 'plan_review' ? STATE_LABEL.plan_review : promptTitle(pending, agent)

/** What the line of a prompt put aside says: which it is (a dialog of the agent's own by its title), and how many
 *  options it has, where they are known. */
export function asideWords(pending: PendingAction, agent?: string): { title: string; count: string | null } {
  const questions = pending.questions ?? []
  const options = questions.length > 1 ? 0 : (questions[0]?.options ?? pending.options ?? []).length
  const own = pending.kind === DIALOG_KIND ? pending.detail?.split('\n')[0]?.trim() : null
  return { title: own || promptTitle(pending, agent), count: options ? `${options} ${options === 1 ? 'option' : 'options'}` : null }
}

/** Whether a prompt can be answered by a bar under the terminal that draws it: its options are known, and one of them
 *  is the whole answer (not a text to type, a form, nor a failed turn). */
export const barAnswers = (pending: PendingAction) => !!pending.options?.length && takesOption(pending)

/** Its options are not known, and may come yet: told by the agent's hook, they are read off its screen a moment later. */
export const optionsMayCome = (pending: PendingAction) => !pending.options?.length && takesOption(pending)

const takesOption = (pending: PendingAction) => !pending.takes_text && !pending.questions?.length && pending.state !== 'error'

/** The bar's line: the dialog's own title; a trust prompt's is its state's name, what it asks about under it. */
const barTitle = (pending: PendingAction, agent?: string, continues?: Continues | null): string =>
  pending.state === 'needs_trust'
    ? STATE_LABEL.needs_trust
    : pending.state === 'error'
      ? promptTitle(pending, agent, continues)
      : asideWords(pending, agent).title

/** The message box stays under it: its text is the answer (a code to type), or how to go on after a failed turn. */
export const keepsComposer = (pending: PendingAction) => !!pending.takes_text || pending.state === 'error'

/**
 * The prompt the agent waits on, docked where the message box is (the conversation view): a "Needs you" line
 * in the state's tone, then the prompt itself (`PendingActionCard`: numbered options, the digits 1–9 picking
 * them from the page), scrolling inside past half the pane. `onReply`: the message box instead, the prompt
 * put aside in one line (`AsideLine`); none where nothing can be written. A prompt that wants typed text
 * (`takes_text`), and a failed turn, keep the message box under them, so they offer no Reply. `overTerminal`: a
 * bar under the terminal that draws the prompt: its options and way out only, the message box under it, and no digit
 * picking from the page (one typed there is the box's or the terminal's). `ready`, `folder`,
 * `onTerminal`: as `PendingActionCard`'s.
 */
export function DockedPrompt({
  daemonId,
  session,
  pending,
  agent,
  onReply,
  onTerminal,
  overTerminal = false,
  ready,
  folder,
  ref,
}: {
  daemonId: string
  session: Session
  pending: PendingAction
  agent?: string
  onReply?: () => void
  onTerminal?: () => void
  overTerminal?: boolean
  ready?: boolean
  folder?: string | null
  ref?: Ref<HTMLElement>
}) {
  const size = useControlSize()
  return (
    <PromptSheet
      ref={ref}
      state={session.state}
      aria-label="Needs you"
      role="region"
      className="max-h-[50%]"
      {...{ [PROMPT_SHEET_ATTR]: '' }}
    >
      <NeedsYouLine
        state={session.state}
        icon={<StatusIcon state={markState(session)} />}
        trail={
          onReply && !keepsComposer(pending) ? (
            <Button variant="ghost" size={size} onClick={onReply}>
              <MessageSquare /> Reply
            </Button>
          ) : null
        }
      >
        {(overTerminal ? barTitle : promptTitle)(pending, agent, continuesOf(session))}
      </NeedsYouLine>
      <PromptSheetBody>
        <RefusalNote daemonId={daemonId} sessionId={session.id} pending={pending} place="sheet" />
        <PendingActionCard
          daemonId={daemonId}
          sessionId={session.id}
          pending={pending}
          continues={continuesOf(session)}
          agent={agent}
          headed
          byNumber={!overTerminal}
          drawn={overTerminal}
          ready={ready}
          onTerminal={onTerminal}
          folder={folder}
        />
      </PromptSheetBody>
    </PromptSheet>
  )
}

/** The prompt put aside while the owner writes instead: its line alone, over the message box, with the way
 *  back to it. */
export function AsideLine({
  session,
  pending,
  agent,
  onBack,
}: {
  session: Session
  pending: PendingAction
  agent?: string
  onBack: () => void
}) {
  const size = useControlSize()
  const { title, count } = asideWords(pending, agent)
  return (
    <NeedsYouLine
      state={session.state}
      icon={<StatusIcon state={markState(session)} />}
      count={count}
      trail={
        <Button variant="ghost" size={size} onClick={onBack}>
          <CornerDownLeft /> Back to it
        </Button>
      }
    >
      {title}
    </NeedsYouLine>
  )
}
