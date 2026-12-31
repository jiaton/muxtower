import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { unwrap } from '@/lib/api/client'
import { otherThread, readAgain, renumbered, threads, type ShownConversation } from '@/lib/api/conversation'
import { conversationTopic, resubscribe, useStreamStatus, useStreamSubscription } from '@/lib/api/streams'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { ranCommands, renumberTo, useOutbox } from '@/lib/outbox'
import { daemonKey } from '@/lib/query'

/** How many of the latest items are read over HTTP. */
const LATEST = 200
/** How often an open conversation asks the daemon for anything newer than it has, while the stream is open
 *  and the page shown: a backstop (the daemon sends a subscription it could not take at first once it can,
 *  and the app subscribes again on an error frame naming it), so a stream that stopped carrying it all the
 *  same is caught up within this long. */
export const CHECK_MS = 60_000

/** A session's structured conversation: the latest items over HTTP, then kept live by the stream
 *  (polled while the stream is down). It always comes to agree with the daemon, with nothing done: read
 *  again on opening, when the stream opens again (`streams.ts`) and when the session comes back (its node
 *  was away), each time in place of what was shown
 *  (`readAgain`: what lies between may never have come). And a stream can stay open without carrying it: a
 *  subscription sent again on reconnecting that the daemon could not take (just after it restarted it may
 *  not know the session yet; an older daemon then never sends it). So every `CHECK_MS`, and when the
 *  session turns `idle` (a turn that ended has items to show), it asks the daemon for one item newer than
 *  the newest shown; if there is one, the stream fell behind: it subscribes again (what opening the view
 *  again does) and reads the latest again. So too when the agent started another conversation (its `thread`: Claude
 *  Code's /clear), or the daemon numbered the same one anew (its `numbering`), which is then shown in place of all: the
 *  seqs of two say nothing of their order. `numbering` is that of the items in `data`, always. */
export function useConversation(daemonId: string, sessionId: string, enabled: boolean, idle = false) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  const status = useStreamStatus((s) => s.status[daemonId])
  const key = daemonKey(daemonId, 'conversation', sessionId)
  useStreamSubscription(daemonId, enabled ? conversationTopic(sessionId) : null)
  const query = useQuery<ShownConversation>({
    queryKey: key,
    enabled: enabled && client !== null,
    staleTime: Infinity,
    gcTime: 60 * 60_000, // going back to a session shows its conversation at once, as it last was,
    refetchOnMount: 'always', // then as it is: its stream was not subscribed meanwhile
    refetchInterval: status === 'open' ? false : status === 'blocked' ? 60_000 : 4000,
    queryFn: async () => {
      const asked = Date.now()
      const { items, thread, numbering } = unwrap(
        await client!.GET('/v1/sessions/{session_id}/conversation', {
          params: { path: { session_id: sessionId }, query: { limit: LATEST, thinking: true } },
        }),
      )
      const before = threads.get(`${daemonId}/${sessionId}`)
      threads.set(`${daemonId}/${sessionId}`, thread ?? null)
      const read = { items, numbering }
      if (!otherThread(before, thread)) {
        const shown = queryClient.getQueryData<ShownConversation>(key)
        renumberTo(`${daemonId}/${sessionId}`, shown, read)
        return readAgain(shown, read)
      }
      ranCommands(`${daemonId}/${sessionId}`, thread!, asked)
      useOutbox.getState().renumber(`${daemonId}/${sessionId}`, undefined, read)
      return read
    },
  })

  // The session has its conversation again (its node was away): it was not subscribed meanwhile, and
  // subscribing sends the latest items only, which may leave a hole or be numbered anew. A first read
  // already on its way is that one.
  const active = enabled && client !== null
  const wasActive = useRef(active)
  useEffect(() => {
    const back = active && !wasActive.current
    wasActive.current = active
    if (back)
      void queryClient.refetchQueries({ queryKey: daemonKey(daemonId, 'conversation', sessionId), exact: true }, { cancelRefetch: false })
  }, [active, daemonId, sessionId, queryClient])

  // Numbered anew, and shown so by a read, whatever asked for it: what the stream brought during that read went with the
  // old numbers, and once a later item comes the check below finds nothing newer. So it subscribes again, which sends
  // the latest: only now, for them to fall on their own numbers.
  const topicKey = `${daemonId}/${sessionId}`
  const drawn = useRef({ topicKey, shown: query.data })
  useEffect(() => {
    const before = drawn.current
    drawn.current = { topicKey, shown: query.data }
    if (active && before.topicKey === topicKey && renumbered(before.shown, query.data?.numbering))
      resubscribe(daemonId, conversationTopic(sessionId))
  }, [active, topicKey, query.data, daemonId, sessionId])

  // Also after a read that failed (the hub just restarted): what is shown is still checked.
  const ready = enabled && client !== null && status === 'open' && query.data !== undefined
  const check = useRef<() => void>(() => {})
  useEffect(() => {
    if (!ready) return
    const queryKey = daemonKey(daemonId, 'conversation', sessionId)
    let stopped = false
    const run = async () => {
      if (globalThis.document?.visibilityState === 'hidden') return
      const shown = () => queryClient.getQueryData<ShownConversation>(queryKey)
      const last = shown()?.items.at(-1)?.seq
      if (last === undefined) return
      try {
        const asked = Date.now()
        const { items, thread, numbering } = unwrap(
          await client!.GET('/v1/sessions/{session_id}/conversation', {
            params: { path: { session_id: sessionId }, query: { after: last, limit: 1 } },
          }),
        )
        const another = otherThread(threads.get(`${daemonId}/${sessionId}`), thread)
        if (stopped) return
        // Numbered anew: told before anything is made of the seqs. It subscribes again once that is shown (above);
        // still without items, nothing is shown of it yet, and the next check asks again.
        if (!another && renumbered(shown(), numbering)) {
          void queryClient.refetchQueries({ queryKey, exact: true })
          return
        }
        if (!another && !items.some((item) => item.seq > last)) return
        if (another) ranCommands(`${daemonId}/${sessionId}`, thread!, asked)
        resubscribe(daemonId, conversationTopic(sessionId))
        void queryClient.refetchQueries({ queryKey, exact: true })
      } catch {
        // Unreachable for now: the next check, or the stream, says more.
      }
    }
    check.current = () => void run()
    const timer = setInterval(() => void run(), CHECK_MS)
    return () => {
      stopped = true
      check.current = () => {}
      clearInterval(timer)
    }
  }, [ready, daemonId, sessionId, client, queryClient])
  // A turn that ended: checked at once (not on every change of state).
  useEffect(() => {
    if (idle && ready) check.current()
  }, [idle, ready])
  // Getters, as the query's own are: its page is drawn again only for what it reads of it.
  return {
    refetch: query.refetch,
    get data() {
      return query.data?.items
    },
    get numbering() {
      return query.data?.numbering
    },
    /** Read since the page opened (or tried to be): until then it is as it was kept from before. */
    get read() {
      return query.isFetchedAfterMount
    },
    get error() {
      return query.error
    },
    get fetchStatus() {
      return query.fetchStatus
    },
  }
}

/** An earlier part of a conversation, from the item `seq` on (a search led there and the latest items do
 *  not reach it). `numbering`: which run of numbers `seq` is of. */
export function useConversationFrom(daemonId: string, sessionId: string, seq: number | null, numbering?: string | null) {
  const client = useDaemonClient(daemonId)
  return useQuery<ConversationItem[]>({
    queryKey: daemonKey(daemonId, 'conversation-from', sessionId, seq, numbering ?? null),
    enabled: seq !== null && client !== null,
    staleTime: 60_000,
    queryFn: async () =>
      unwrap(
        await client!.GET('/v1/sessions/{session_id}/conversation', {
          params: { path: { session_id: sessionId }, query: { around: seq ?? 0, limit: 60, thinking: true } },
        }),
      ).items,
  })
}
