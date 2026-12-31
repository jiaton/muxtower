import { create } from 'zustand'
import type { ShownConversation } from './api/conversation'
import type { ConversationItem } from './api/types'
import type { Picture } from './attachment-drafts'
import { randomId } from './id'
import { isSlashCommand } from './slash-command'

/** How long a sent message waits to show up in its conversation before it is said to be unconfirmed. */
export const CONFIRM_MS = 60_000
/** How long a message the conversation lacks may wait once the session stopped working, before it is said
 *  not to have gone in (its transcript is read every second or two). */
export const GRACE_MS = 10_000

/** What goes with a message: its pictures (as Blobs: drawn here, and sent again), and its files' names and upload ids. */
export interface OutgoingAttachments {
  images?: Pick<Picture, 'id' | 'blob' | 'type'>[]
  files?: string[]
  attachments?: string[]
}

/** What is kept in the background, of drafts (`attachment-drafts.ts`) and of what was sent here (`bounded`): this many with pictures,
 *  and this many bytes. */
export const MAX_DRAFTS = 8
export const BACKGROUND_BYTES = 100 * 1024 * 1024

export const hasAttachments = (m: OutgoingAttachments) => !!m.images?.length || !!m.attachments?.length

/** A message sent to a session with a conversation, shown in it until the conversation has it.
 *  `afterSeq`: the newest item the conversation had when it was sent; only a later prompt confirms it. */
export interface Outgoing extends OutgoingAttachments {
  id: string
  text: string
  sentAt: number
  afterSeq: number
  /** The numbering `afterSeq` is of (`ShownConversation`): items of another one do not confirm it. */
  numbering?: string | null
  /** Let go here: how many pictures, and the ids of its uploads. Only to know its prompt by, never to send. */
  gone?: { pictures: number; uploads: string[] }
  /** Its request is still on its way (after that, it waits for the conversation). */
  sending: boolean
  /** The prompt that confirmed it: it is the conversation's now, and that prompt confirms no other. */
  seq?: number
  /** Sent while the agent was working: it waits in the agent's queue, taken in after its current step (a tool
   *  call, or the reply it is writing), or at once with Send now. */
  queued?: boolean
  /** Held by the hub while the session showed a dialog: typed in once it has gone. */
  held?: boolean
  /** Its request failed (why, as the daemon or the browser said): not sent; shown with Retry. */
  failed?: string
  /** It failed because the agent's input box cannot be seen: it can be sent all the same (Send anyway). */
  boxUnseen?: boolean
  /** A command to the agent's CLI (`unechoed`), which its conversation may never record: it is not waited for
   *  there, and leaves once delivered. */
  unechoed?: boolean
}

/** What a waiting message looks like: on its way, in the agent's queue, sent and waiting for the
 *  conversation, waited for too long, not taken in (the session stopped working without it), or not sent
 *  at all (its request failed). */
export type OutgoingState = 'sending' | 'held' | 'queued' | 'waiting' | 'unconfirmed' | 'undelivered' | 'failed'

export interface ShownOutgoing extends Outgoing {
  state: OutgoingState
}

interface Outbox {
  /** Per session (`daemonId/sessionId`, as drafts are keyed), in the order sent. Not persisted: a
   *  reload shows the conversation as the daemon has it. */
  sent: Record<string, Outgoing[]>
  add: (
    key: string,
    text: string,
    afterSeq: number,
    queued?: boolean,
    unechoed?: boolean,
    attached?: OutgoingAttachments,
    numbering?: string | null,
  ) => string
  settle: (key: string, id: string, held?: boolean) => void
  /** Its request failed: it stays, said so, until sent again or put away. */
  fail: (key: string, id: string, reason: string, boxUnseen?: boolean) => void
  /** Marks messages confirmed (by the prompt that did); once every one is, the session's are dropped. */
  confirm: (key: string, seqs: Map<string, number>) => void
  /** Its conversation was numbered anew: what waits is moved to the new numbers (`moved`), before they are shown.
   *  `old` undefined: another conversation, of which the old place says nothing; `afterSeq` is judged there as ever. */
  renumber: (key: string, old: ShownConversation | undefined, now: ShownConversation) => void
  remove: (key: string, ids: string[]) => void
  /** The sessions' pictures and uploads go, as their drafts do (`forgetAttachments`): the session ended, or the pairing
   *  the uploads belong to did. The messages stay, each in its state (`letGo`): one that went out is still waited for. */
  forget: (matches: (key: string) => boolean) => void
  /** The dialog has gone: what was held for it is typed in now, and waited for from now. */
  release: (key: string) => void
}

/** Whether anything but its words went with it, let go since or not. */
const cameWith = (m: Outgoing) => hasAttachments(m) || !!m.gone

/** What of a message is gone, and what sending it again (`button`) sends now; undefined when it has all it had. */
export function lostOf(m: Outgoing, button: string): string | undefined {
  if (!m.gone) return undefined
  const { pictures, uploads } = m.gone
  const named = [pictures && (pictures > 1 ? 'pictures' : 'picture'), uploads.length && (uploads.length > 1 ? 'files' : 'file')]
  const gone = `its ${named.filter(Boolean).join(' and ')} ${pictures + uploads.length > 1 ? 'are' : 'is'} gone`
  if (!canSendAgain(m)) return gone
  return `${gone}: ${button} sends ${hasAttachments(m) ? 'the rest' : 'only the words'}`
}

/** Whether anything is left of it to send. */
export const canSendAgain = (m: Outgoing) => !!m.text.trim() || hasAttachments(m)

/** A message without its pictures' bytes (and, `uploads`, without the uploads to send again: its session or pairing
 *  ended). It never goes by itself, and its state stays: only what is said of one that failed changes, also when nothing
 *  of it is left to send again. */
function letGo(m: Outgoing, uploads: boolean): Outgoing {
  const gone = {
    pictures: (m.gone?.pictures ?? 0) + (m.images?.length ?? 0),
    uploads: [...(m.gone?.uploads ?? []), ...(uploads ? (m.attachments ?? []) : [])],
  }
  const left: Outgoing = { ...m, gone, images: undefined, ...(uploads ? { attachments: undefined } : {}) }
  return m.failed === undefined ? left : { ...left, failed: lostOf(left, 'Retry') }
}

/** Past the limits, pictures go: first those of messages delivered (the conversation shows them soon), then of those
 *  that failed, the newest last (the one to send again). Never of one whose request is on its way. */
function bounded(sent: Outbox['sent']): Outbox['sent'] {
  const holding = Object.values(sent)
    .flat()
    .filter((m) => m.images?.length)
  const bytes = (m: Outgoing) => m.images!.reduce((n, p) => n + p.blob.size, 0)
  let count = holding.length
  let total = holding.reduce((n, m) => n + bytes(m), 0)
  const rank = (m: Outgoing) => (m.failed === undefined ? 0 : 1)
  const dropped = new Set<string>()
  for (const m of holding.filter((m) => !m.sending).sort((a, b) => rank(a) - rank(b) || a.sentAt - b.sentAt)) {
    if (count <= MAX_DRAFTS && total <= BACKGROUND_BYTES) break
    dropped.add(m.id)
    count--
    total -= bytes(m)
  }
  if (!dropped.size) return sent
  const next: Outbox['sent'] = {}
  for (const [key, list] of Object.entries(sent)) {
    const left = list.map((m) => (dropped.has(m.id) ? letGo(m, false) : m))
    if (left.some((m) => m.seq === undefined)) next[key] = left
  }
  return next
}

export const useOutbox = create<Outbox>()((set) => ({
  sent: {},
  add: (key, text, afterSeq, queued, unechoed, attached, numbering) => {
    const id = randomId()
    const entry: Outgoing = {
      id,
      text,
      ...(attached?.images?.length ? { images: attached.images } : {}),
      ...(attached?.files?.length ? { files: attached.files } : {}),
      ...(attached?.attachments?.length ? { attachments: attached.attachments } : {}),
      sentAt: Date.now(),
      afterSeq,
      ...(numbering !== undefined ? { numbering } : {}),
      sending: true,
      ...(queued ? { queued } : {}),
      ...(unechoed ? { unechoed } : {}),
    }
    set((s) => ({ sent: bounded({ ...s.sent, [key]: [...(s.sent[key] ?? []), entry] }) }))
    return id
  },
  settle: (key, id, held) =>
    set((s) => {
      const list = s.sent[key]
      if (!list) return s
      return {
        sent: bounded({ ...s.sent, [key]: list.map((m) => (m.id === id ? { ...m, sending: false, ...(held ? { held } : {}) } : m)) }),
      }
    }),
  fail: (key, id, reason, boxUnseen) =>
    set((s) => ({
      sent: bounded({
        ...s.sent,
        // With its pictures let go meanwhile, that is what matters now: what Retry can still send.
        [key]: (s.sent[key] ?? []).map((m) =>
          m.id === id ? { ...m, sending: false, failed: lostOf(m, 'Retry') ?? reason, ...(boxUnseen ? { boxUnseen } : {}) } : m,
        ),
      }),
    })),
  confirm: (key, seqs) =>
    set((s) => {
      // The conversation shows its pictures now: their bytes are let go.
      const list = (s.sent[key] ?? []).map((m) => (seqs.has(m.id) ? { ...m, seq: seqs.get(m.id), images: undefined } : m))
      const sent = { ...s.sent, [key]: list }
      // Nothing left waiting: a message sent from now on waits for a prompt after all of these anyway.
      if (list.every((m) => m.seq !== undefined)) delete sent[key]
      return { sent }
    }),
  renumber: (key, old, now) =>
    set((s) => {
      if (!s.sent[key]) return s
      const list = old ? moved(s.sent[key], old, now) : s.sent[key].map((m) => ({ ...m, numbering: now.numbering }))
      const sent = { ...s.sent, [key]: list }
      if (list.every((m) => m.seq !== undefined)) delete sent[key]
      return { sent }
    }),
  release: (key) =>
    set((s) => {
      const list = s.sent[key]
      if (!list?.some((m) => m.held)) return s
      const now = Date.now()
      return { sent: { ...s.sent, [key]: list.map((m) => (m.held ? { ...m, held: false, sentAt: now } : m)) } }
    }),
  forget: (matches) =>
    set((s) => {
      const held = Object.keys(s.sent).filter((key) => matches(key) && s.sent[key]!.some(hasAttachments))
      if (!held.length) return s
      const sent = { ...s.sent }
      for (const key of held) {
        sent[key] = sent[key]!.map((m) => (hasAttachments(m) ? letGo(m, true) : m))
        if (sent[key].every((m) => m.seq !== undefined)) delete sent[key]
      }
      return { sent }
    }),
  remove: (key, ids) =>
    set((s) => {
      const left = (s.sent[key] ?? []).filter((m) => !ids.includes(m.id))
      const sent = { ...s.sent, [key]: left }
      if (left.every((m) => m.seq !== undefined)) delete sent[key] // nothing left waiting
      return { sent }
    }),
}))

/** Input its agent's CLI runs itself, which its conversation may never show: a slash command (Claude Code may write no
 *  prompt for a local one, only a `local_command` event; Codex writes none), or a line its prompt runs as a shell
 *  command (the session's `shell_prefixes`, as its runtime declares them). Told by the message itself, never by the
 *  agent. Only where the session confirms a typed message's Enter (`submit_checked`) is it let go once delivered:
 *  elsewhere nothing but its conversation tells, and it is waited for there as any message. */
export const isUnechoed = (text: string, shellPrefixes: readonly string[] = []) => {
  const start = text.trimStart()
  return isSlashCommand(text) || shellPrefixes.some((prefix) => prefix && start.startsWith(prefix))
}

/** Delivered, as far as anything will tell: its request went through (an Enter the agent did not take is said by
 *  the session's own `unsent`, which is why only a session with `submit_checked` marks it `unechoed`), and, if it waited in the agent's queue, the agent has stopped working since. For
 *  input the conversation may never show (`unechoed`): it leaves then, neither waited for nor said not sent. */
export const delivered = (message: Outgoing, working: boolean) =>
  !!message.unechoed && !message.sending && message.failed === undefined && !(message.queued && working)

// How a prompt may be recorded otherwise than typed: Claude Code wraps pasted text in tags (older versions
// kept only a placeholder for it), and spacing changes.
const PASTED = /<\/?pasted_content\b[^>]*>/g
const PLACEHOLDER = /\[(?:Pasted text|Image) #\d+[^\]]*\]/g
const keyOf = (text: string) => text.replace(PASTED, '').replace(/\s+/g, '')
/** What agents write where a picture went in: `[Image]`, `[Image #1]`, `<image>`, `<image name=[Image #1]>`. */
const PICTURE = /<\/?image\b[^>]*>|\[Image(?: #\d+)?\]/g
/** The words of a message or a prompt without its pictures: their placeholders, or the paths they were pasted as. */
const wordsOf = (text: string, paths: string[]) => keyOf(paths.reduce((left, path) => left.replaceAll(path, ''), text).replace(PICTURE, ''))

// Older quotes can contain a blank math strut. Only compare a cleaned copy of the outgoing
// quote line, never remove zero-width breaks inside text or use that copy for placeholders.
function candidate(message: Outgoing) {
  const key = keyOf(message.text)
  const clean = message.text.replace(/^>[ \t\u200b]+$/gm, '>')
  const files = [...(message.gone?.uploads ?? []), ...(message.attachments ?? [])]
  const pictures = !files.length && !!(message.images?.length || message.gone?.pictures)
  return {
    message,
    key,
    clean,
    stripped: clean === message.text ? undefined : keyOf(clean),
    files,
    pictures,
    plain: !files.length && !pictures,
  }
}

export const newestSeq = (items: ConversationItem[] | undefined) => (items ?? []).reduce((max, i) => Math.max(max, i.seq), -1)

/** A prompt as messages are compared with it. */
function promptOf({ seq, text, media, images }: ConversationItem) {
  const paths = [...(media ?? []).flatMap((m) => m.path ?? []), ...(images ?? [])]
  const raw = text ?? ''
  const key = keyOf(raw)
  const bare = keyOf(raw.replace(PASTED, '').replace(PLACEHOLDER, ''))
  const shows = !!media?.length || !!images?.length || raw.search(PICTURE) >= 0 // a picture, or its placeholder
  return { seq, raw, key, bare, paths, shows, words: wordsOf(raw, paths) }
}

type Match = (m: ReturnType<typeof candidate>, p: ReturnType<typeof promptOf>) => boolean
const sameWords: Match = (m, p) => [m.message.text, m.clean].some((text) => wordsOf(text, p.paths) === p.words)
/** How a prompt may be a message's, the surest first. */
const MATCHES: Match[] = [
  // Files go in as their paths, each holding its upload's id: whatever became of the words, that is the message.
  (m, p) => m.files.length > 0 && m.files.every((id) => p.raw.includes(id)),
  (m, p) => m.plain && m.message.text === p.raw,
  (m, p) => m.plain && p.key.length > 0 && m.key === p.key,
  (m, p) => m.plain && m.stripped === p.key && /[^>]/.test(p.key),
  // With pictures: before the placeholders below, or a picture sent alone would confirm any words waiting.
  (m, p) => m.pictures && p.shows && sameWords(m, p),
  (m, p) => m.pictures && m.key.length > 0 && sameWords(m, p), // recorded without a sign of its pictures
  (m, p) =>
    !m.files.length &&
    p.bare.length < p.key.length &&
    m.key.includes(p.bare) &&
    (m.plain || (m.key.length > 0 && p.raw.includes('[Pasted text #'))),
]

/** Reserve exact echoes across the whole batch before trying spacing, quote struts, attachments and finally
 *  paste placeholders. Equal sends wait in order. A relaxed match between distinct candidates
 *  cannot tell us which one went in. Each prompt stays claimed across conversation updates. A message whose
 *  `afterSeq` is of another numbering than these items (`numbering`) is not looked for in them. */
export function confirmed(sent: Outgoing[], items: ConversationItem[], numbering?: string | null): Map<string, number> {
  const done = new Map<string, number>()
  const comparable = (m: Outgoing) => m.numbering === undefined || numbering === undefined || m.numbering === numbering
  const open = sent.filter((m) => m.seq === undefined && m.failed === undefined && comparable(m)).map(candidate)
  if (!open.length) return done
  const used = new Set(sent.flatMap((m) => (m.seq === undefined ? [] : [m.seq])))
  // A conversation started again (/clear) has all its seqs below the old watermark.
  const newest = newestSeq(items)
  const after = (m: Outgoing) => (m.afterSeq > newest ? -1 : m.afterSeq)
  const prompts = items
    .filter((i) => i.kind === 'prompt' && open.some(({ message }) => i.seq > after(message)))
    .sort((a, b) => a.seq - b.seq)
    .map(promptOf)

  for (const matches of MATCHES) {
    for (const prompt of prompts) {
      if (used.has(prompt.seq)) continue
      const eligible = open.filter((m) => !done.has(m.message.id) && prompt.seq > after(m.message) && matches(m, prompt))
      const first = eligible[0]?.message
      if (!first || eligible.some(({ message }) => message.text !== first.text)) continue
      used.add(prompt.seq)
      done.set(first.id, prompt.seq)
    }
  }
  return done
}

const alike = (a: ConversationItem | undefined, b: ConversationItem) =>
  a?.kind === b.kind && a.text === b.text && a.tool_name === b.tool_name

/** Where in `items` the `others` begin, and how many agree from there: at least three, or all up to the end of either.
 *  Where the most do; of equal places the last, as what is taken for too late is only said not to be delivered. */
function beginsIn(items: ConversationItem[], others: ConversationItem[]) {
  let best = { at: -1, agree: 0 }
  for (let at = 0; at < items.length; at++) {
    const most = Math.min(items.length - at, others.length)
    let agree = 0
    while (agree < most && alike(items[at + agree], others[agree]!)) agree++
    if (agree >= Math.max(1, best.agree) && (agree >= 3 || agree === most)) best = { at, agree }
  }
  return best
}

/** What was sent to a conversation since numbered anew: each message waits after the same place in the new items (`now`)
 *  as it did in those shown before (`old`). That place is found by counting the prompts with its words, as only they
 *  could be taken for it: as many as there were before it are not it. Fewer there than that, or nothing in common with
 *  what was shown: which is which cannot be told, so only a prompt after all of these confirms it (said "Not delivered"
 *  wrongly rather than delivered wrongly). Nothing shown before (its first message): nothing was there to be taken for it.
 *  What confirmed a message already is counted, and let go: its prompt's seq is of the old numbers. */
export function moved(sent: Outgoing[], old: ShownConversation, now: ShownConversation): Outgoing[] {
  const done = confirmed(sent, old.items, old.numbering)
  const taken = new Set([...sent.flatMap((m) => (m.seq === undefined ? [] : [m.seq])), ...done.values()])
  const prompts = ({ items }: ShownConversation, from = 0) =>
    items
      .slice(from)
      .filter((i) => i.kind === 'prompt')
      .map(promptOf)
  const newestOld = newestSeq(old.items)
  const before = prompts(old)
  // The new items may reach further back than those shown did (what lies before these was never counted), or less far.
  const within = beginsIn(now.items, old.items)
  const beyond = beginsIn(old.items, now.items)
  const start = within.agree >= beyond.agree ? within.at : 0 // -1: nothing in common
  const after = prompts(now, Math.max(0, start))
  return sent.flatMap((m) => {
    if (m.numbering !== undefined && m.numbering === now.numbering) return [m] // moved already
    if (m.seq !== undefined || done.has(m.id)) return []
    const to = (afterSeq: number) => [{ ...m, afterSeq, numbering: now.numbering }]
    if (m.numbering !== undefined && m.numbering !== old.numbering) return to(newestSeq(now.items))
    if (!old.items.length) return to(-1)
    if (start < 0) return to(newestSeq(now.items))
    const its = candidate(m)
    const mine = (p: ReturnType<typeof promptOf>) => MATCHES.some((matches) => matches(its, p))
    const upTo = m.afterSeq > newestOld ? -1 : m.afterSeq
    const count = before.filter((p) => (p.seq <= upTo || taken.has(p.seq)) && mine(p)).length
    if (!count) return to(now.items[start - 1]?.seq ?? -1)
    return to(after.filter(mine)[count - 1]?.seq ?? newestSeq(now.items))
  })
}

/** The conversation comes to show `now`: where that is numbered otherwise than what it showed, what waits is moved there.
 *  Also from none shown to none: a message sent to a conversation with no items yet has the numbering said then. */
export function renumberTo(key: string, shown: ShownConversation | undefined, now: ShownConversation) {
  if (shown?.numbering === undefined || now.numbering === undefined || shown.numbering === now.numbering) return
  if (now.items.length || !shown.items.length) useOutbox.getState().renumber(key, shown, now)
}

/** `idleSince`: since when the session has not been working (null while it works); `atPrompt`: it shows a
 *  dialog now. Held for a dialog: waiting while it shows; once gone, it went in then (waited for from then). */
export const stateOf = (message: Outgoing, now: number, idleSince: number | null = null, atPrompt = false): OutgoingState => {
  if (message.failed !== undefined) return 'failed'
  if (message.sending) return 'sending'
  if (message.held && atPrompt) return 'held'
  if (idleSince !== null && now - Math.max(idleSince, message.sentAt) >= GRACE_MS) return 'undelivered'
  // Queued only while the agent works: once it stops, a message is in the conversation or about to be.
  if (message.queued && idleSince === null) return 'queued'
  return now - message.sentAt >= CONFIRM_MS ? 'unconfirmed' : 'waiting'
}

/** When each session's newest conversation (`Conversation.thread`) was first seen, by `daemonId/sessionId`. */
const threadsSeen = new Map<string, { thread: string; at: number }>()

/** The agent started another conversation, `thread` (Claude Code's /clear), told `at` (by a stream frame, or a read
 *  asked then): the slash commands sent before it was first seen went in (one of them started it), whether or not
 *  the new conversation shows them. No longer waited for. One sent since (a /model right after the /clear, before the
 *  conversation was read again) is still waited for. */
export function ranCommands(key: string, thread: string, at: number) {
  const seen = threadsSeen.get(key)
  const since = seen?.thread === thread ? seen.at : at
  if (seen?.thread !== thread) threadsSeen.set(key, { thread, at })
  const { sent, remove } = useOutbox.getState()
  const ran = (sent[key] ?? []).filter(
    (m) => m.seq === undefined && m.failed === undefined && m.sentAt <= since && !cameWith(m) && isSlashCommand(m.text),
  )
  if (ran.length)
    remove(
      key,
      ran.map((m) => m.id),
    )
}
