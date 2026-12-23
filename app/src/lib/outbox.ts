import { create } from 'zustand'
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

/** What is kept in the background, of drafts (`attachment-drafts.ts`) and of what failed here: this many with pictures,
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
  add: (key: string, text: string, afterSeq: number, queued?: boolean, unechoed?: boolean, attached?: OutgoingAttachments) => string
  settle: (key: string, id: string, held?: boolean) => void
  /** Its request failed: it stays, said so, until sent again or put away. */
  fail: (key: string, id: string, reason: string) => void
  /** Marks messages confirmed (by the prompt that did); once every one is, the session's are dropped. */
  confirm: (key: string, seqs: Map<string, number>) => void
  remove: (key: string, ids: string[]) => void
  /** The sessions' pictures and uploads go, as their drafts do (`forgetAttachments`): the session ended, or the pairing
   *  the uploads belong to did. The owner's words stay, as not sent (`without`). */
  forget: (matches: (key: string) => boolean) => void
  /** The dialog has gone: what was held for it is typed in now, and waited for from now. */
  release: (key: string) => void
}

/** A message without its pictures (and, `files`, without its uploads): not sent, saying what is gone and what Retry sends
 *  now. Gone whole when nothing else is left of it. One the conversation has only lets go of them. */
function without(m: Outgoing, files: boolean): Outgoing[] {
  const pictures = m.images?.length ?? 0
  const uploads = files ? (m.attachments?.length ?? 0) : 0
  const left = { ...m, images: undefined, ...(files ? { files: undefined, attachments: undefined } : {}) }
  if (m.seq !== undefined) return [left]
  if (!m.text.trim() && !hasAttachments(left)) return []
  const named = [pictures && (pictures > 1 ? 'pictures' : 'picture'), uploads && (uploads > 1 ? 'files' : 'file')].filter(Boolean)
  const gone = `its ${named.join(' and ')} ${pictures + uploads > 1 ? 'are' : 'is'} gone`
  return [{ ...left, sending: false, held: false, failed: `${gone}: Retry sends ${hasAttachments(left) ? 'the rest' : 'only the words'}` }]
}

/** Past the limits, the pictures of the messages that failed first go. Those on their way keep theirs. */
function bounded(sent: Outbox['sent']): Outbox['sent'] {
  const holding = Object.values(sent)
    .flat()
    .filter((m) => m.images?.length)
    .sort((a, b) => a.sentAt - b.sentAt)
  const bytes = (m: Outgoing) => m.images!.reduce((n, p) => n + p.blob.size, 0)
  let count = holding.length
  let total = holding.reduce((n, m) => n + bytes(m), 0)
  const dropped = new Set<string>()
  for (const m of holding) {
    if (count <= MAX_DRAFTS && total <= BACKGROUND_BYTES) break
    if (m.failed === undefined) continue
    dropped.add(m.id)
    count--
    total -= bytes(m)
  }
  if (!dropped.size) return sent
  const next: Outbox['sent'] = {}
  for (const [key, list] of Object.entries(sent)) {
    const left = list.flatMap((m) => (dropped.has(m.id) ? without(m, false) : [m]))
    if (left.some((m) => m.seq === undefined)) next[key] = left
  }
  return next
}

export const useOutbox = create<Outbox>()((set) => ({
  sent: {},
  add: (key, text, afterSeq, queued, unechoed, attached) => {
    const id = randomId()
    const entry: Outgoing = {
      id,
      text,
      ...(attached?.images?.length ? { images: attached.images } : {}),
      ...(attached?.files?.length ? { files: attached.files } : {}),
      ...(attached?.attachments?.length ? { attachments: attached.attachments } : {}),
      sentAt: Date.now(),
      afterSeq,
      sending: true,
      ...(queued ? { queued } : {}),
      ...(unechoed ? { unechoed } : {}),
    }
    set((s) => ({ sent: bounded({ ...s.sent, [key]: [...(s.sent[key] ?? []), entry] }) }))
    return id
  },
  settle: (key, id, held) =>
    set((s) => {
      // It went after all, though its pictures were let go meanwhile (`without`): not to be sent again.
      const list = (s.sent[key] ?? []).filter((m) => m.id !== id || m.failed === undefined)
      const sent = { ...s.sent, [key]: list.map((m) => (m.id === id ? { ...m, sending: false, ...(held ? { held } : {}) } : m)) }
      if (list.every((m) => m.seq !== undefined)) delete sent[key]
      return { sent }
    }),
  fail: (key, id, reason) =>
    set((s) => ({
      sent: bounded({
        ...s.sent,
        // What was already said of it stands: that its pictures are gone, and what Retry sends.
        [key]: (s.sent[key] ?? []).map((m) => (m.id === id ? { ...m, sending: false, failed: m.failed ?? reason } : m)),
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
        sent[key] = sent[key]!.flatMap((m) => (hasAttachments(m) ? without(m, true) : [m]))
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
  const files = message.attachments ?? []
  const pictures = !files.length && !!message.images?.length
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

/** Reserve exact echoes across the whole batch before trying spacing, quote struts, attachments and finally
 *  paste placeholders. Equal sends wait in order. A relaxed match between distinct candidates
 *  cannot tell us which one went in. Each prompt stays claimed across conversation updates. */
export function confirmed(sent: Outgoing[], items: ConversationItem[]): Map<string, number> {
  const done = new Map<string, number>()
  const open = sent.filter((m) => m.seq === undefined && m.failed === undefined).map(candidate)
  if (!open.length) return done
  const used = new Set(sent.flatMap((m) => (m.seq === undefined ? [] : [m.seq])))
  // A conversation started again (/clear) has all its seqs below the old watermark.
  const newest = newestSeq(items)
  const after = (m: Outgoing) => (m.afterSeq > newest ? -1 : m.afterSeq)
  const prompts = items
    .filter((i) => i.kind === 'prompt' && open.some(({ message }) => i.seq > after(message)))
    .sort((a, b) => a.seq - b.seq)
    .map(({ seq, text, media, images }) => {
      const paths = [...(media ?? []).flatMap((m) => m.path ?? []), ...(images ?? [])]
      const raw = text ?? ''
      const key = keyOf(raw)
      const bare = keyOf(raw.replace(PASTED, '').replace(PLACEHOLDER, ''))
      const shows = !!media?.length || !!images?.length || raw.search(PICTURE) >= 0 // a picture, or its placeholder
      return { seq, raw, key, bare, paths, shows, words: wordsOf(raw, paths) }
    })

  function claim(matches: (m: ReturnType<typeof candidate>, prompt: (typeof prompts)[number]) => boolean) {
    for (const prompt of prompts) {
      if (used.has(prompt.seq)) continue
      const eligible = open.filter((m) => !done.has(m.message.id) && prompt.seq > after(m.message) && matches(m, prompt))
      const first = eligible[0]?.message
      if (!first || eligible.some(({ message }) => message.text !== first.text)) continue
      used.add(prompt.seq)
      done.set(first.id, prompt.seq)
    }
  }
  type Match = Parameters<typeof claim>[0]
  const sameWords: Match = (m, p) => [m.message.text, m.clean].some((text) => wordsOf(text, p.paths) === p.words)
  // Files go in as their paths, each holding its upload's id: whatever became of the words, that is the message.
  claim((m, p) => m.files.length > 0 && m.files.every((id) => p.raw.includes(id)))
  claim((m, p) => m.plain && m.message.text === p.raw)
  claim((m, p) => m.plain && p.key.length > 0 && m.key === p.key)
  claim((m, p) => m.plain && m.stripped === p.key && /[^>]/.test(p.key))
  // With pictures: before the placeholders below, or a picture sent alone would confirm any words waiting.
  claim((m, p) => m.pictures && p.shows && sameWords(m, p))
  claim((m, p) => m.pictures && m.key.length > 0 && sameWords(m, p)) // recorded without a sign of its pictures
  claim(
    (m, p) =>
      !m.files.length &&
      p.bare.length < p.key.length &&
      m.key.includes(p.bare) &&
      (m.plain || (m.key.length > 0 && p.raw.includes('[Pasted text #'))),
  )
  return done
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
    (m) => m.seq === undefined && m.failed === undefined && m.sentAt <= since && !hasAttachments(m) && isSlashCommand(m.text),
  )
  if (ran.length)
    remove(
      key,
      ran.map((m) => m.id),
    )
}
