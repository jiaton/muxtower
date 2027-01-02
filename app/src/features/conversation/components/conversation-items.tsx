// The conversation's rows: an item (a prompt, a reply, a question or approval, a shared file), a run of tool
// calls, and the messages on their way (waiting to be taken in, or sent and not in it yet).
import { Clamp } from '@/components/ui/clamp'
import { CircleX, RotateCw, X } from 'lucide-react'
import { memo, useContext, useEffect, useMemo, useState, type ComponentProps, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Markdown, picturesIn } from '@/components/ui/markdown'
import { FileLinks, type OpenFile } from '@/components/ui/markdown-link'
import { PlacedPictures, type PlacePicture } from '@/components/ui/markdown-image'
import type { ConversationItem } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { canSendAgain, lostOf, type ShownOutgoing } from '@/lib/outbox'
import { useObjectUrl } from '@/lib/use-object-url'
import { itemMedia, mediaAt, rowMedia } from '../model/gallery'
import { plural, toolName, toolRunSummary, type ToolsRow } from '../model/rows'
import { ConversationImages, MediaThumb } from './conversation-images'
import { OpenLinked } from './linked-file'
import { SharedFileItem } from './shared-file'
import { Thought } from './thought'
import { Chevron, Spinner } from '@/components/ui/indicators'
import { bubble, found, ink, look } from '@/components/ui/intents'

/** How long a message the agent has not taken in waits before it offers to be sent again. */
export const SEND_AGAIN_MS = 10 * 60_000

/** Where the conversation is read from, for the images and shared files its items show. */
export interface ConversationSource {
  daemonId: string
  sessionId: string
  /** Whether a file its agent links in a reply can be opened (`capabilities.linked_files`). */
  linkedFiles?: boolean
  /** Which run of numbers its items' seqs are of (`ShownConversation`): under another one a seq is another item. */
  numbering?: string | null
}

// A row is drawn again only when what it shows changed (items that did not keep their objects, `mergeItems`):
// a new item at the end of a long conversation does not parse every reply's Markdown again.
const sameSource = (a?: ConversationSource, b?: ConversationSource) =>
  a === b ||
  (!!a && !!b && a.daemonId === b.daemonId && a.sessionId === b.sessionId && a.linkedFiles === b.linkedFiles && a.numbering === b.numbering)
const sameItem = (a: { item: ConversationItem; source?: ConversationSource; focused?: boolean }, b: typeof a) =>
  a.item === b.item && a.focused === b.focused && sameSource(a.source, b.source)
const sameRun = (a: RunProps, b: RunProps) =>
  a.run.steps.length === b.run.steps.length &&
  a.run.steps.every((step, i) => step === b.run.steps[i]) &&
  a.live === b.live &&
  sameSource(a.source, b.source) &&
  a.followingReply === b.followingReply

/** Whether the reader opened a row (a tool run, a long prompt's Show more), kept by the view: a row drawn
 *  again after it was scrolled far away opens as it was left. */
export interface Opened {
  opened?: boolean
  onToggle?: (open: boolean) => void
}

interface RunProps {
  run: ToolsRow
  source?: ConversationSource
  followingReply?: ConversationItem
  /** The agent is at this run now: its latest thought stands under its line. */
  live?: boolean
  /** Which of its thoughts the reader opened. */
  thoughtOpened?: (item: ConversationItem) => Opened
}

function Images({
  source,
  items,
  followingReply,
  sent,
}: {
  source?: ConversationSource
  items: ConversationItem[]
  followingReply?: ConversationItem
  sent?: boolean
}) {
  const media = useMemo(() => rowMedia(items, followingReply), [items, followingReply])
  return source ? <ConversationImages daemonId={source.daemonId} sessionId={source.sessionId} media={media} sent={sent} /> : null
}

function ToolCall({ tool }: { tool: ConversationItem }) {
  return (
    <>
      <p className={`${ink.meta} flex items-center gap-1.5`}>
        {tool.status === 'running' ? <Spinner className="size-3.5" label="Running" /> : null}
        {tool.status === 'error' ? <CircleX className={`${ink.danger} size-3.5`} aria-label="Failed" /> : null}
        <span className={ink.strong}>{toolName(tool)}</span>
        {tool.description ? <span className="min-w-0 truncate">{tool.description}</span> : null}
      </p>
      {tool.text ? (
        <pre className={`${look.output} max-h-40 overflow-auto px-2 py-1 break-all whitespace-pre-wrap`}>{tool.text}</pre>
      ) : null}
    </>
  )
}

/** A run of tool calls as one line ("Ran 4 commands (2 failed) · 3 thoughts", or a single call's own description)
 *  that opens to the calls and the thoughts among them, so the prose stays readable. */
export const ToolRun = memo(function ToolRun({
  run,
  source,
  followingReply,
  live = false,
  thoughtOpened,
  opened = false,
  onToggle,
}: RunProps & Opened) {
  const [open, setOpen] = useState(opened)
  const summary = toolRunSummary(run.items)
  const thoughts = run.steps.length - run.items.length
  const latest = live && !open ? run.steps.findLast((step) => step.kind === 'thinking') : undefined
  return (
    <div>
      <Button
        variant="plain"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open)
          onToggle?.(!open)
        }}
        className={`${ink.quietAction} flex max-w-full flex-col items-start text-left`}
      >
        <span className="flex max-w-full items-start gap-1.5">
          {summary.running ? <Spinner className="mt-0.5" /> : null}
          <span className="min-w-0">
            {summary.text}
            {summary.failed ? <span className={ink.danger}> ({summary.failed} failed)</span> : null}
            {thoughts ? ` · ${plural(thoughts, 'thought')}` : null}
          </span>
          <Chevron open={open} className="mt-0.5 size-4" />
        </span>
        {latest ? <span className="max-w-full truncate">{latest.text}</span> : null}
      </Button>
      {open ? (
        <ul className={`${look.rule.left} mt-2 flex flex-col gap-2 pl-3`}>
          {run.steps.map((step) => (
            <li key={step.seq} className="flex flex-col gap-1">
              {step.kind === 'thinking' ? <Thought item={step} source={source} {...thoughtOpened?.(step)} /> : <ToolCall tool={step} />}
            </li>
          ))}
        </ul>
      ) : null}
      <div className="mt-2 empty:hidden">
        <Images source={source} items={run.items} followingReply={followingReply} />
      </div>
    </div>
  )
}, sameRun)

/** A prompt can contain only line breaks, control characters or invisible formatting marks. */
function visiblePrompt(text?: string | null) {
  return text && /[^\s\p{Cf}\p{Cc}]/u.test(text) ? text : null
}

/** A reply's Markdown, with the files its item lists where the text puts them (`![…](path)`), and the rest of
 *  them below. Only those: a path the daemon does not list for the item is named, never asked for. A file it links
 *  opens by a tap (`LinkedFiles`), but not one a helper of the agent links: anyone's words may be in those. */
function Reply({ item, source, focused }: { item: ConversationItem; source?: ConversationSource; focused: boolean }) {
  const text = item.text ?? ''
  const media = useMemo(() => rowMedia([item]), [item])
  const below = useMemo(() => {
    const placed = new Set(picturesIn(text).map((src) => mediaAt(media, src)))
    return media.filter((m) => !placed.has(m))
  }, [text, media])
  const daemonId = source?.daemonId
  const sessionId = source?.sessionId
  const place = useMemo<PlacePicture | null>(() => {
    if (daemonId === undefined || sessionId === undefined) return null
    return (src, name) => {
      const at = mediaAt(media, src)
      if (!at) return name
      return (
        // In a link, a press on the picture opens the picture, not the link as well.
        <span
          className="inline-flex max-w-full align-bottom"
          onClick={(e) => (e.target as Element).closest('button') && e.preventDefault()}
        >
          <MediaThumb daemonId={daemonId} sessionId={sessionId} media={at} hidden={name} />
        </span>
      )
    }
  }, [daemonId, sessionId, media])
  const openLinked = useContext(OpenLinked)
  const opens = !!source?.linkedFiles && !item.helper
  const open = useMemo<OpenFile | null>(
    () => (opens && openLinked ? (link) => openLinked(item.seq, link) : null),
    [opens, openLinked, item.seq],
  )
  return (
    <div className={cn('flex flex-col gap-2', found(focused))}>
      <PlacedPictures.Provider value={place}>
        <FileLinks.Provider value={open}>
          <Markdown>{text}</Markdown>
        </FileLinks.Provider>
      </PlacedPictures.Provider>
      {source ? <ConversationImages daemonId={source.daemonId} sessionId={source.sessionId} media={below} /> : null}
    </div>
  )
}

export const ItemView = memo(function ItemView({
  item,
  source,
  focused = false,
  opened = false,
  onToggle,
}: {
  item: ConversationItem
  source?: ConversationSource
  focused?: boolean
} & Opened) {
  if (item.kind === 'prompt') {
    const text = visiblePrompt(item.text) ?? (source && itemMedia(item).length ? null : '(no text)')
    return (
      <div className="flex flex-col items-end gap-1.5">
        <Images source={source} items={[item]} sent />
        {text && (
          <div className={bubble({ state: 'prompt', focused })}>
            <Clamp key={String(focused)} open={focused || opened} onToggle={onToggle}>
              {text}
            </Clamp>
          </div>
        )}
      </div>
    )
  }
  if (item.kind === 'thinking') return <Thought item={item} source={source} opened={opened} onToggle={onToggle} />
  if (item.kind === 'reply') return <Reply item={item} source={source} focused={focused} />
  if (item.kind === 'shared' && item.shared)
    return (
      <div className={found(focused)}>
        <SharedFileItem item={item} source={source} />
      </div>
    )
  const label = item.kind === 'question' ? 'Question' : (item.tool_name ?? 'Approval')
  return (
    <div className={`${look.alertCard} ${ink.body} px-3 py-2`}>
      <p className={ink.strong}>
        {label} · <span className={ink.quiet}>{item.status}</span>
      </p>
      {item.text ? <pre className={`${ink.codeSmall} mt-1 whitespace-pre-wrap`}>{item.text}</pre> : null}
    </div>
  )
}, sameItem)

/** A message the conversation does not have yet: its bubble, and under it the line about it. On a touch screen
 *  8 px apart: the line's small buttons (Send now, Resend) reach 8 px past their edges there (`SMALL_HIT`), and
 *  must not reach the bubble (its Show more). */
function SentColumn(props: ComponentProps<'div'>) {
  return <div className="flex flex-col items-end gap-1 wrap-anywhere pointer-coarse:gap-2" {...props} />
}

/** A message the conversation has that the agent has not taken in yet (a `pending` prompt): faded, with
 *  where it waits (`waiting`: the Claude app's Deliver, for a session open there); a while on, still not
 *  taken in (denied there, or the dialog put away), it offers to be sent again. */
export function WaitingPrompt({
  item,
  waiting,
  onSendAgain,
}: {
  item: ConversationItem
  waiting: string
  onSendAgain?: (text: string) => void
}) {
  const [seen] = useState(() => Date.now())
  const since = item.at ? Date.parse(item.at) : seen
  const [late, setLate] = useState(() => Date.now() - since >= SEND_AGAIN_MS)
  useEffect(() => {
    if (late) return
    const timer = setTimeout(() => setLate(true), Math.max(0, since + SEND_AGAIN_MS - Date.now()))
    return () => clearTimeout(timer)
  }, [late, since])
  return (
    <SentColumn data-waiting>
      <div className={bubble({ state: 'pending' })}>
        <Clamp>{visiblePrompt(item.text) ?? '(no text)'}</Clamp>
      </div>
      <p className={cn('flex flex-wrap items-center justify-end gap-x-1', ink.meta)}>
        <span>{waiting}</span>
        {late && onSendAgain ? (
          <Button size="xs" variant="ghost" onClick={() => onSendAgain(item.text ?? '')}>
            <RotateCw aria-hidden /> Not delivered? Send again
          </Button>
        ) : null}
      </p>
    </SentColumn>
  )
}

const OUTGOING_LABEL: Record<ShownOutgoing['state'], string> = {
  sending: 'Sending',
  held: 'Waiting · goes in when the session is back at its prompt',
  queued: 'Queued · goes in after the agent’s current step',
  waiting: 'Sent',
  unconfirmed: 'Sent, not in the conversation yet',
  undelivered: 'Not delivered',
  failed: 'Not sent',
}

/** What a queued message offers: sending it in now (`action`), more about that (`detail`, a line under
 *  it), and what came of it (`note`, in its label's place). */
export interface QueuedOffer {
  note: string | null
  action: ReactNode
  detail?: ReactNode
}

function OutgoingThumb({ blob, index }: { blob: Blob; index: number }) {
  const url = useObjectUrl(blob)
  return (
    <span className={`${look.pendingPanel} size-16 overflow-hidden`}>
      {url ? <img src={url} alt={`Picture ${index + 1}`} className="block size-full object-cover" /> : null}
    </span>
  )
}

/** A message sent that the conversation does not have yet: a prompt, faded until it does. Queued while the
 *  agent works (`queued`: what can be done about it); one it did not take in (it stopped working without it) can be sent again; one either way
 *  not in the conversation can be put away (its text stays readable until then). */
export function OutgoingView({
  message,
  onDismiss,
  onResend,
  sessionName,
  queued,
}: {
  message: ShownOutgoing
  sessionName?: string
  queued?: QueuedOffer
  onDismiss?: (id: string) => void
  /** `boxUnseenOk`: sent all the same, though the agent's input box cannot be seen. */
  onResend?: (message: ShownOutgoing, boxUnseenOk?: boolean) => void
}) {
  const stuck = message.state === 'unconfirmed' || message.state === 'undelivered' || message.state === 'failed'
  const failed = message.state === 'failed'
  const offer = message.state === 'queued' ? queued : undefined
  const gone = message.gone?.pictures ?? 0
  const hasMedia = Boolean(message.images?.length || message.files?.length || gone)
  const lost = message.state === 'undelivered' ? lostOf(message, 'Resend') : undefined
  const hasText = Boolean(visiblePrompt(message.text))
  return (
    <SentColumn data-outgoing={message.state}>
      {message.images?.length ? (
        <div className="flex max-w-full flex-wrap justify-end gap-1.5">
          {message.images.map((img, i) => (
            <OutgoingThumb key={img.id} blob={img.blob} index={i} />
          ))}
        </div>
      ) : null}
      {gone && !message.images?.length ? (
        <span className={`${look.pendingPanel} ${ink.meta} px-2 py-1`}>{gone > 1 ? `${gone} pictures` : 'Picture'}</span>
      ) : null}
      {message.files?.length ? (
        <div className="flex max-w-full flex-wrap justify-end gap-1.5">
          {message.files.map((name, i) => (
            <span key={`${name}-${i}`} className={`${look.pendingPanel} ${ink.meta} max-w-48 truncate px-2 py-1`}>
              {name}
            </span>
          ))}
        </div>
      ) : null}
      {hasText || !hasMedia ? (
        <div className={bubble({ state: message.state === 'undelivered' || failed ? 'undelivered' : 'pending' })}>
          <Clamp>{message.text}</Clamp>
        </div>
      ) : null}
      <p
        role={failed ? 'alert' : offer?.note ? 'status' : undefined}
        className={cn(
          'flex flex-wrap items-center justify-end',
          offer?.action ? 'gap-2' : 'gap-1',
          failed ? ink.noteDanger : message.state === 'undelivered' || offer?.note ? ink.noteWarning : ink.meta,
        )}
      >
        {message.state === 'sending' ? <Spinner className="size-3" /> : null}
        {offer ? (
          // Beside its action, on two lines if need be; the action goes under it where there is no room for that.
          <span className="min-w-0 flex-1 basis-56 text-right text-balance">{offer.note ?? OUTGOING_LABEL.queued}</span>
        ) : failed && message.failed ? (
          `Not sent: ${message.failed}`
        ) : message.state === 'held' && sessionName ? (
          `Waiting · goes in when ${sessionName} is back at its prompt`
        ) : (
          OUTGOING_LABEL[message.state]
        )}
        {lost ? ` · ${lost}` : null}
        {offer?.action}
        {(message.state === 'undelivered' || failed) && onResend && canSendAgain(message) ? (
          <Button size="xs" variant="ghost" onClick={() => onResend(message)}>
            <RotateCw aria-hidden /> {failed ? 'Retry' : 'Resend'}
          </Button>
        ) : null}
        {failed && message.boxUnseen && onResend && canSendAgain(message) ? (
          <Button size="xs" variant="ghost" onClick={() => onResend(message, true)}>
            Send anyway
          </Button>
        ) : null}
        {stuck && onDismiss ? (
          <Button variant="ghost" size="icon-xs" aria-label="Dismiss" onClick={() => onDismiss(message.id)}>
            <X aria-hidden />
          </Button>
        ) : null}
      </p>
      {offer?.detail ? <div className="text-right">{offer.detail}</div> : null}
    </SentColumn>
  )
}
