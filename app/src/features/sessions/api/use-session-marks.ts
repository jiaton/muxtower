import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { check, createDaemonClient } from '@/lib/api/client'
import { listingFrom } from '@/lib/api/listing'
import type { NotifyLevel, Session } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey } from '@/lib/query'
import { whyNotSent } from '@/lib/use-outbox'
import { useMarkFailed } from '../mark-failed-store'

/** The owner's marks on a session (read, hidden, pinned, which pushes it sends, auto-read) live on its daemon, so every device agrees. These
 *  mutations take any daemon (one call can mark a whole list) and show the change in the cached list at
 *  once; other devices hear it through the daemon's stream. */

function clientOf(daemonId: string) {
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === daemonId)
  return daemon?.token && !daemon.rejected ? createDaemonClient({ url: daemon.url, token: daemon.token }) : null
}

type Client = NonNullable<ReturnType<typeof clientOf>>

interface Marked {
  daemonId: string
  sessionId: string
}

/** A session's name in a message: a long one cut after a word. */
const named = (name: string) => {
  const chars = [...name]
  return chars.length <= 32
    ? name
    : `${chars
        .slice(0, 32)
        .join('')
        .replace(/\s+\S*$/, '')}…`
}

const fieldsOf = (patch: Partial<Session>) => Object.keys(patch) as (keyof Session)[]

/** A mark, shown at once. One that could not be saved, or not even sent, is put back as it was, and said
 *  (`MarkFailedBanner`; not with `said` false, where the caller says it): only what this request set, so not one set
 *  again since (its own request counts), nor one that another device changed meanwhile. */
function useMark<V extends Marked>({
  key,
  send,
  set,
  what,
  said = true,
}: {
  key: string[]
  send: (client: Client, mark: V) => Promise<unknown>
  /** What it changes in the listed session. */
  set: (mark: V, session: Session) => Partial<Session>
  /** What could not be done, after "Could not". */
  what: (mark: V, name: string) => string
  said?: boolean
}) {
  const queryClient = useQueryClient()
  const patch = ({ daemonId, sessionId }: Marked, change: (session: Session) => Partial<Session>) =>
    queryClient.setQueryData<Session[]>(daemonKey(daemonId, 'sessions'), (list) =>
      list?.map((s) => (s.id === sessionId ? { ...s, ...change(s) } : s)),
    )
  return useMutation({
    mutationKey: key,
    mutationFn: async (mark: V) => {
      const client = clientOf(mark.daemonId)
      if (!client) throw new Error('This device is not paired with its daemon.')
      await send(client, mark)
    },
    onMutate: (mark: V) => {
      useMarkFailed.getState().say(null)
      const session = queryClient.getQueryData<Session[]>(daemonKey(mark.daemonId, 'sessions'))?.find((s) => s.id === mark.sessionId)
      if (!session) return undefined
      const now = set(mark, session)
      if (fieldsOf(now).some((field) => session[field] !== now[field])) patch(mark, () => now)
      return { before: session, now }
    },
    onError: (error, mark, context) => {
      const last = queryClient
        .getMutationCache()
        .findAll({ mutationKey: key })
        .map((m) => m.state.variables as V | undefined)
        .findLast((v) => v?.daemonId === mark.daemonId && v.sessionId === mark.sessionId)
      if (last !== mark) return
      if (context) {
        const { before, now } = context
        patch(mark, (s) => Object.fromEntries(fieldsOf(now).map((field) => [field, s[field] === now[field] ? before[field] : s[field]])))
      }
      if (said)
        useMarkFailed.getState().say(`Could not ${what(mark, context ? named(context.before.name) : 'the session')}: ${whyNotSent(error)}`)
      void queryClient.invalidateQueries({ queryKey: daemonKey(mark.daemonId, 'sessions') }) // an earlier one may have failed too
    },
  })
}

export interface MarkRead extends Marked {
  /** False: unread, to come back to. */
  read: boolean
}

const sendRead = async (client: Client, { sessionId, read }: MarkRead) =>
  check(await client.POST('/v1/sessions/{session_id}/read', { params: { path: { session_id: sessionId } }, body: { read } }))

export function useMarkRead() {
  return useMark<MarkRead>({
    key: ['read-session'],
    send: sendRead,
    set: ({ read }) => ({ unread: !read }),
    what: ({ read }, name) => `mark ${name} as ${read ? 'read' : 'unread'}`,
  })
}

/** Marks a session read by itself: the session page, as it opens and every half minute. It is not drawn again as each
 *  request starts and ends (twice per session opened, while its views are still coming in). One that fails is neither
 *  put back nor said: nobody asked for it, the next follows, and unread again it would be sent again at once, and again. */
export function useSendRead(): (mark: MarkRead) => void {
  const queryClient = useQueryClient()
  return useCallback(
    (mark: MarkRead) =>
      void queryClient
        .getMutationCache()
        .build(queryClient, {
          mutationFn: async (asked: MarkRead) => {
            const client = clientOf(asked.daemonId)
            if (client) await sendRead(client, asked)
          },
          // The cached list changes only when there is something to change.
          onMutate: ({ daemonId, sessionId, read }: MarkRead) => {
            const key = daemonKey(daemonId, 'sessions')
            if (queryClient.getQueryData<Session[]>(key)?.some((s) => s.id === sessionId && s.unread === read))
              queryClient.setQueryData<Session[]>(key, (all) => all?.map((s) => (s.id === sessionId ? { ...s, unread: !read } : s)))
          },
        })
        .execute(mark)
        .catch(() => {}),
    [queryClient],
  )
}

export interface HideSession extends Marked {
  hidden: boolean
}

/** `said` false: its caller says that it failed. */
export function useHideSession({ said }: { said?: boolean } = {}) {
  return useMark<HideSession>({
    key: ['hide-session'],
    send: async (client, { sessionId, hidden }) =>
      check(await client.POST('/v1/sessions/{session_id}/hide', { params: { path: { session_id: sessionId } }, body: { hidden } })),
    set: ({ hidden }, session) => ({ hidden, listing: listingFrom({ ...session, hidden }) }),
    what: ({ hidden }, name) => (hidden ? `hide ${name}` : `show ${name} again`),
    said,
  })
}

export interface PinSession extends Marked {
  pinned: boolean
}

/** Every pin on its way. */
export const PIN = ['pin-session']

export function usePinSession() {
  return useMark<PinSession>({
    key: PIN,
    send: async (client, { sessionId, pinned }) =>
      check(await client.POST('/v1/sessions/{session_id}/pin', { params: { path: { session_id: sessionId } }, body: { pinned } })),
    set: ({ pinned }) => ({ pinned }),
    what: ({ pinned }, name) => `${pinned ? 'pin' : 'unpin'} ${name}`,
  })
}

export interface SessionNotify extends Marked {
  level: NotifyLevel
}

export function useSessionNotify() {
  return useMark<SessionNotify>({
    key: ['notify-session'],
    send: async (client, { sessionId, level }) =>
      check(await client.PUT('/v1/sessions/{session_id}/notify', { params: { path: { session_id: sessionId } }, body: { level } })),
    set: ({ level }) => ({ notify: level }),
    what: (_, name) => `change the notifications of ${name}`,
  })
}

export interface SessionAutoRead extends Marked {
  /** Its finished turns marked read as they end (a chatty worker); what needs the owner still shows. */
  autoRead: boolean
}

export function useSessionAutoRead() {
  return useMark<SessionAutoRead>({
    key: ['auto-read-session'],
    send: async (client, { sessionId, autoRead }) =>
      check(
        await client.PUT('/v1/sessions/{session_id}/auto-read', {
          params: { path: { session_id: sessionId } },
          body: { auto_read: autoRead },
        }),
      ),
    // On, its finished turns no longer count as unread (marked unread by hand comes back from the daemon).
    set: ({ autoRead }) => (autoRead ? { auto_read: true, unread: false } : { auto_read: false }),
    what: ({ autoRead }, name) => `${autoRead ? 'start' : 'stop'} marking ${name} read automatically`,
  })
}
