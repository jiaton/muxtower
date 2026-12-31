import type { ConversationItem } from './types'

/** The newest items a conversation keeps here, as the daemon does: a session left open for hours does not
 *  grow without end (each one rendered, and kept, for as long as the tab is open). */
export const MAX_ITEMS = 400

/** Conversation items are keyed by `seq`; a changed item (a tool finishing, a prompt answered) arrives
 *  again with the same seq and replaces the old one. A stream frame carries only items that are new or
 *  changed, so each replaces what it has without being compared (items have no revision to compare by).
 *  Only the newest `MAX_ITEMS` are kept. */
export function mergeItems(shown: ConversationItem[] | undefined, incoming: ConversationItem[]): ConversationItem[] {
  const bySeq = new Map((shown ?? []).map((item) => [item.seq, item]))
  for (const item of incoming) bySeq.set(item.seq, item)
  const merged = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
  return merged.length > MAX_ITEMS ? merged.slice(-MAX_ITEMS) : merged
}

/** The latest items, read again over HTTP (on opening, after a reconnect, or when the stream fell behind),
 *  in place of what is shown: what is shown from before them may lie across a gap that was never received
 *  (a daemon restart, a stream that stopped carrying it), and must not be shown as if nothing happened
 *  there. Kept: what the stream brought newer than them meanwhile. Not compared item by item: an item can
 *  change in place with nothing to tell it by but all its fields, and a re-read is rare (its drawn rows are
 *  drawn again once; a reply's Markdown is kept by its text). */
export function caughtUp(shown: ConversationItem[] | undefined, latest: ConversationItem[]): ConversationItem[] {
  if (!shown?.length) return latest
  if (!latest.length) return shown
  const end = latest.at(-1)!.seq
  return latest.concat(shown.filter((item) => item.seq > end))
}

/** Whether two items say the same, whatever their numbers. */
export const alike = (a: ConversationItem | undefined, b: ConversationItem) =>
  a?.kind === b.kind && a.text === b.text && a.tool_name === b.tool_name

/** A conversation as it is shown (what the query's cache holds): its items, and which run of numbers their seqs are of
 *  (`Conversation.numbering`; null: not known to change; undefined: its daemon did not say). Kept together, so nothing
 *  that goes by a seq ever takes the items of one numbering for those of another. */
export interface ShownConversation {
  items: ConversationItem[]
  numbering?: string | null
}

/** Whether the items shown are numbered otherwise than the daemon now says: a seq then means another item. */
export const renumbered = (shown: ShownConversation | undefined, now: string | null | undefined) =>
  !!shown?.items.length && shown.numbering !== undefined && now !== undefined && shown.numbering !== now

/** The latest items, read again, as they are then shown. Numbered anew, they are shown in place of all: what the stream
 *  brought under the old numbers cannot be told from newer ones. Empty, they change nothing, the numbering either: a
 *  source may be numbered anew before its items are loaded, and is asked again until they are. */
export function readAgain(shown: ShownConversation | undefined, read: ShownConversation): ShownConversation {
  if (shown?.items.length && !read.items.length) return shown
  return renumbered(shown, read.numbering) ? read : { ...read, items: caughtUp(shown?.items, read.items) }
}

/** What is shown once a frame's items joined it, which are not numbered otherwise (`renumbered`). The first to say a
 *  numbering says it for all; one that says none (null: an older node, or not known to change) leaves it as it is. */
export const joined = (shown: ShownConversation | undefined, frame: ShownConversation): ShownConversation => ({
  items: mergeItems(shown?.items, frame.items),
  numbering: frame.numbering ?? shown?.numbering,
})

/** Which of the agent's conversations each one shown is of (`Conversation.thread`), by `daemonId/sessionId`: set as
 *  it is read over HTTP. */
export const threads = new Map<string, string | null>()

/** Whether a stream frame is from a conversation the agent started again (Claude Code's /clear: a new transcript,
 *  whose items have seqs of their own, from its start). By its `thread`, when the frame and the one shown name one;
 *  else (a daemon that names none, a source without threads) by an item not shown, older than the newest shown:
 *  within one conversation a new item is always newer. Not merged: the conversation is read again. */
export function startedOver(
  shown: ConversationItem[] | undefined,
  incoming: ConversationItem[],
  thread?: string | null,
  shownThread?: string | null,
): boolean {
  if (thread != null && shownThread != null) return thread !== shownThread
  const newest = shown?.at(-1)?.seq
  if (newest === undefined) return false
  const seqs = new Set(shown!.map((item) => item.seq))
  return incoming.some((item) => item.seq < newest && !seqs.has(item.seq))
}

/** Whether a conversation read is of another one than was read before (`Conversation.thread`): shown in place of
 *  all, never with what was shown (`caughtUp`), as seqs of two conversations say nothing of their order. */
export const otherThread = (before: string | null | undefined, now: string | null | undefined) =>
  before != null && now != null && before !== now
