import { Check, RotateCw, Send, SquareTerminal, X } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Clamp } from '@/components/ui/clamp'
import { OptionNumber } from '@/components/ui/prompt-sheet'
import { cn } from '@/lib/cn'
import { useControlSize } from '@/lib/use-control-size'
import { DIALOG_KIND, dialogReason, errorWords } from '@/lib/agent-state'
import type { Continues, PendingAction } from '@/lib/api/types'
import { asksForTerminal, canTryAgain, cardOf } from '@/lib/continues'
import { clockAt, timeLeft } from '@/lib/time'
import { useNow } from '@/lib/use-now'
import { useAnswer, useAnswerState, useApprove, useDeny, useRetry } from '../api/use-approval'
import { cutShort, leftOutMark, leftOutWords } from '../model/request-cut'
import { usePickByNumber } from '../hooks/use-pick-by-number'
import { LimitTaps } from './limit-taps'
import { needsForm, QuestionForm } from './question-form'

import { ink, look } from '@/components/ui/intents'

/** What the agent is waiting for, and a way out of it: Cancel for a question, Deny for a permission (how the agent is
 *  told differs by agent: a key, or a refusal through its server).
 *  A question the agent's hook told (AskUserQuestion) is answered from what it asked: its options' text, descriptions
 *  and mockups are never read off the screen, which draws them side by side with other things. Anything else is one
 *  button per choice on screen.
 *  The way out is in the form's action row, or on the line that says there is nothing to pick; under a list where one
 *  tap answers, it is the last row, as wide as the options, but in another tone and without a number. */
/** `agent`: its runtime's label (`runtimeLabel`), which names whose dialog it is. `headed`: a line above it
 *  already says what is asked (`PromptSheet`'s), so it does not say it again. `byNumber`: the digits 1–9 pick
 *  its options from the page (it is the prompt in front). Each option is numbered either way. `drawn`: the terminal
 *  over it shows what is asked, so only the choices are here, and for trust what is to be trusted, whole (the
 *  terminal is short with the choices up). `folder`: the session's, said for a trust prompt that names none, as what
 *  muxtower knows and not the prompt. `continues`: the session's, for a failed turn; `onTerminal` shows its terminal, where
 *  it has one and that is not in front. `ready`: false while it has just taken another's place (`usePromptReady`): its
 *  buttons and digits take nothing yet. */
export function PendingActionCard({
  daemonId,
  sessionId,
  pending,
  continues,
  agent,
  headed = false,
  byNumber = false,
  drawn = false,
  ready = true,
  folder,
  onTerminal,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction
  continues?: Continues | null
  agent?: string
  headed?: boolean
  byNumber?: boolean
  drawn?: boolean
  ready?: boolean
  folder?: string | null
  onTerminal?: () => void
}) {
  const size = useControlSize()
  const approve = useApprove(daemonId, sessionId, pending)
  const answer = useAnswer(daemonId, sessionId, pending)
  const deny = useDeny(daemonId, sessionId, pending)
  const { under, isUnder, error } = useAnswerState(daemonId, sessionId, pending) // from the other view, or before a redraw, too
  const busy = under || !ready
  const options = pending.options ?? []
  const missing = drawn ? null : leftOutWords(pending, !!onTerminal)
  const choosing = !pending.takes_text && !pending.questions?.length && pending.kind !== 'peer_message'
  const pick = (key: string) => !isUnder() && approve.mutate(key)
  usePickByNumber(options.length, (n) => !busy && pick(options[n]!.key), byNumber && choosing)
  if (pending.kind === 'peer_message') return <PeerMessage pending={pending} missing={missing} busy={busy} error={error} pick={pick} />
  if (pending.state === 'error')
    return (
      <FailedTurn
        daemonId={daemonId}
        sessionId={sessionId}
        pending={pending}
        continues={continues}
        headed={headed}
        onTerminal={onTerminal}
      />
    )
  const dialog = pending.kind === DIALOG_KIND
  // A question read off the screen has choices only; its state says it is one.
  const asked = pending.state === 'needs_answer' || !!pending.questions?.length || !!pending.takes_text
  const [word, title] = dialog ? ['Esc', 'Sends Esc to the agent'] : asked ? ['Cancel', 'Leaves it unanswered'] : ['Deny', 'Refuses it']
  const out = { title, disabled: busy, onClick: () => !isUnder() && deny.mutate() }
  const noWayOut = pending.can_deny === false // no key says no to it: one of its choices may, else its terminal
  const leave = noWayOut ? null : (
    <Button variant="outline" size={size} {...out}>
      <X /> {word}
    </Button>
  )
  /** Under the options, its icon in their numbers' column; `rowSize`: theirs (a question's have none). */
  const leaveRow = (rowSize: 'sm' | 'md' | null) =>
    noWayOut ? null : (
      <Button
        variant="secondary"
        size={rowSize}
        className={cn('h-auto justify-start py-2 text-left', !rowSize && 'px-3', size === 'md' ? 'min-h-10' : 'min-h-8')}
        {...out}
      >
        <span className="flex size-5 shrink-0 items-center justify-center">
          <X />
        </span>
        {word}
      </Button>
    )

  return (
    <div className="flex flex-col gap-3">
      {drawn ? (
        pending.state === 'needs_trust' && pending.detail ? (
          <p className={`${ink.codeBody} break-all`}>{pending.detail}</p>
        ) : null
      ) : dialog ? (
        <div className="flex flex-col gap-1">
          {headed ? null : <p className={ink.eyebrow}>{dialogReason(agent)}</p>}
          {pending.detail ? (
            <p className={ink.body}>
              <RequestText pending={pending} />
            </p>
          ) : null}
        </div>
      ) : (pending.tool_name && !headed) || pending.detail ? (
        <div className="flex flex-col gap-1">
          {pending.tool_name && !headed ? <p className={ink.eyebrow}>{pending.tool_name}</p> : null}
          {pending.detail ? (
            <pre className={`${look.panel} ${ink.codeBody} max-h-40 overflow-auto px-3 py-2 whitespace-pre-wrap`}>
              <RequestText pending={pending} />
            </pre>
          ) : null}
        </div>
      ) : null}
      {missing ? <p className={ink.hint}>{missing}</p> : null}
      {pending.state === 'needs_trust' && !pending.detail && folder ? (
        <p className={`${ink.hint} break-all`}>This session's folder: {folder}</p>
      ) : null}
      <ResetsLine at={pending.resets_at} />
      {pending.note ? <p className={ink.hint}>{pending.note}</p> : null}
      {pending.takes_text ? (
        <div className="flex items-center gap-2">
          <p className={cn(ink.hint, 'min-w-0 flex-1')}>
            {pending.login ? 'Type the code in the message box and send' : 'Type your answer in the message box and send'}
          </p>
          {leave}
        </div>
      ) : pending.questions?.length ? (
        <QuestionForm
          key={pending.request_id} // another prompt never gets this one's draft
          questions={pending.questions!}
          busy={busy}
          leave={needsForm(pending.questions) ? leave : leaveRow(null)}
          byNumber={byNumber}
          onSubmit={(answers, typed) => !isUnder() && answer.mutate({ answers, typed })}
        />
      ) : options.length ? (
        <div className="flex flex-col gap-2">
          {options.map((option, n) => {
            const usual = option.key === pending.recommended
            return (
              <Button
                key={option.key}
                variant={usual ? 'approve' : 'outline'}
                size={size}
                className={cn('h-auto justify-start py-2 text-left whitespace-normal', size === 'md' ? 'min-h-10' : 'min-h-8')}
                disabled={busy}
                aria-keyshortcuts={byNumber && n < 9 ? String(n + 1) : undefined}
                onClick={() => pick(option.key)}
              >
                <OptionNumber n={n + 1} filled={usual} />
                <span className="min-w-0 flex-1">{option.label}</span>
                {usual ? <Check aria-hidden /> : null}
              </Button>
            )
          })}
          {pending.more_choices ? <p className={ink.hint}>More choices in the terminal</p> : null}
          {leaveRow(size)}
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <p className={cn(ink.hint, 'min-w-0 flex-1')}>
            {dialog || pending.more_choices || noWayOut
              ? 'Answer it on the screen, with the keys there.'
              : 'Waiting for the choices to appear on screen…'}
          </p>
          {leave}
        </div>
      )}
      {error ? <Banner tone="error">{error.message}</Banner> : null}
    </div>
  )
}

/** What is asked, and where a part of it is missing, how much. */
function RequestText({ pending }: { pending: PendingAction }) {
  const mark = leftOutMark(pending)
  if (!mark || !pending.detail) return pending.detail
  return (
    <>
      {cutShort(pending.detail.trimEnd())} <span className={ink.hint}>{mark}</span>
    </>
  )
}

/** When a usage limit the agent shows lifts (`resets_at`): "Resets in 2h 00m · tomorrow 22:11". Nothing while
 *  it is not said (an older daemon never says it) or has passed. */
function ResetsLine({ at }: { at?: string | null }) {
  const now = useNow()
  const until = at ? Date.parse(at) : NaN
  if (!(until > now)) return null
  return (
    <p className={ink.hint}>
      Resets in {timeLeft(until, now, true)} · {clockAt(until, now)}
    </p>
  )
}

/** Its last turn failed: why, in the agent's words, and how it goes on. Nothing to choose or deny; Try again lets the
 *  next task held for it through (a daemon that says no `error` has none to ask). One stopped at a
 *  usage limit it can go on from says how that stands instead, with what the hub offers, and Try again only where a task waits. */
function FailedTurn({
  daemonId,
  sessionId,
  pending,
  continues,
  headed,
  onTerminal,
}: {
  daemonId: string
  sessionId: string
  pending: PendingAction
  continues?: Continues | null
  headed: boolean
  onTerminal?: () => void
}) {
  const size = useControlSize()
  const retry = useRetry(daemonId, sessionId)
  const now = useNow()
  const card = continues ? cardOf(continues, now, !!onTerminal) : null
  const { title, then } = card ?? errorWords(pending)
  const again = card ? canTryAgain(continues!) : !!pending.error
  return (
    <div className="flex flex-col gap-3">
      {headed ? null : <p className={ink.eyebrow}>{title}</p>}
      {pending.detail && !card ? <p className={`${ink.body} whitespace-pre-wrap`}>{pending.detail}</p> : null}
      {card ? null : <ResetsLine at={pending.resets_at} />}
      <p className={card ? ink.body : ink.hint}>{then}</p>
      <LimitTaps daemonId={daemonId} sessionId={sessionId} continues={card && continues ? continues : null}>
        {card && asksForTerminal(continues!) && onTerminal ? (
          <Button variant="outline" size={size} onClick={onTerminal}>
            <SquareTerminal /> Open terminal
          </Button>
        ) : null}
        {again ? (
          <Button variant="outline" size={size} disabled={retry.isPending} onClick={() => retry.mutate()}>
            <RotateCw /> Try again
          </Button>
        ) : null}
      </LimitTaps>
      {retry.data ? (
        <p role="status" className={ink.hint}>
          {!retry.data.held
            ? 'Nothing is waiting for it: send it a message to go on.'
            : 'The next one waiting goes once its message box is empty.'}
        </p>
      ) : null}
      {retry.error ? <Banner tone="error">{retry.error.message}</Banner> : null}
    </div>
  )
}

/** A message from another agent session that Claude Code holds for the owner: who sent it, what it says,
 *  and its own two choices, Deliver and Deny. Neither is a default: nothing delivers it by accident. */
function PeerMessage({
  pending,
  missing,
  busy,
  error,
  pick,
}: {
  pending: PendingAction
  missing: string | null
  busy: boolean
  error: Error | null
  pick: (key: string) => void
}) {
  const options = pending.options ?? []
  const deliver = options.find((o) => /^Deliver\b/i.test(o.label))
  const deny = options.find((o) => /^Deny\b/i.test(o.label))
  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <p className={ink.eyebrow}>Message from {pending.sender ?? 'another session'}</p>
        {pending.detail ? (
          <div className={`${look.panel} ${ink.body} px-3 py-2 whitespace-pre-wrap`}>
            <Clamp>
              <RequestText pending={pending} />
            </Clamp>
          </div>
        ) : null}
        {missing ? <p className={ink.hint}>{missing}</p> : null}
      </div>
      {deliver && deny ? (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={busy} onClick={() => pick(deliver.key)}>
            <Send /> Deliver
          </Button>
          <Button variant="outline" disabled={busy} onClick={() => pick(deny.key)}>
            <X /> Deny
          </Button>
        </div>
      ) : (
        <p className={ink.hint}>Waiting for the choices to appear on screen…</p>
      )}
      {error ? <Banner tone="error">{error.message}</Banner> : null}
    </div>
  )
}
