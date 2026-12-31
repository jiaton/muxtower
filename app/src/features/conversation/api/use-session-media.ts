import { useQuery, useQueryClient, type Query, type QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useSyncExternalStore } from 'react'
import { unwrap } from '@/lib/api/client'
import type { ConversationItem } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { mediaKind } from '@/lib/media'
import { daemonKey } from '@/lib/query'
import { isPassing } from '../model/media-state'
import { keptIfSame } from './media-blob'
import { isGone } from './use-shared-file'

const isVideo = (path: string) => mediaKind(path) === 'video'

/** A picture or video an item shows (`ConversationItem.media`): a file it names, by its path as written, or
 *  an image inside a tool's result, by its item and place (`numbering`: of the item's seq, `ConversationSource`). */
export type MediaTarget =
  { from: 'file'; path: string } | { from: 'inline'; seq: number; index: number; inlineId?: string; numbering?: string | null }

export const mediaKey = (daemonId: string, sessionId: string, t: MediaTarget) =>
  t.from === 'file'
    ? daemonKey(daemonId, 'media', sessionId, 'file', t.path)
    : daemonKey(daemonId, 'media', sessionId, 'inline', t.seq, t.index, t.inlineId ?? null, t.numbering ?? null)

/**
 * Its bytes, fetched with the daemon's token as a blob (an <img> or <video> could not send it), for an object
 * URL: whole, at most 25 MB (the daemon refuses more, 413), so a video seeks within it with no Range of its
 * own and no token in a URL. A thumbnail and its large view share it. An image in a tool's result is kept for
 * the page's life; a file until a newer reply asks again (`useRefreshFileMedia`), or `refetch` (its machine was away). Nothing is asked for without a `target`, nor while not `enabled`
 * (a video's tile: what an earlier open found is read all the same).
 */
export function useSessionMedia(daemonId: string, sessionId: string, target: MediaTarget | undefined, enabled = true) {
  const client = useDaemonClient(daemonId)
  const cache = useQueryClient()
  const queryKey = target ? mediaKey(daemonId, sessionId, target) : daemonKey(daemonId, 'media', sessionId, '-')
  const byItself = !(target?.from === 'file' && isVideo(target.path)) // a video may be large, or playing
  return useQuery<Blob>({
    queryKey,
    enabled: enabled && client !== null && target !== undefined,
    staleTime: Infinity,
    refetchOnWindowFocus: byItself,
    refetchOnReconnect: byItself,
    retry: false,
    queryFn: async () => {
      if (target!.from === 'file')
        return keptIfSame(
          cache.getQueryData<Blob>(queryKey),
          unwrap(
            await client!.GET('/v1/sessions/{session_id}/media', {
              params: { path: { session_id: sessionId }, query: { path: target!.path } },
              parseAs: 'blob',
              cache: 'no-cache', // ask the daemon each time; an older one lets the browser keep it a day
            }),
          ),
        )
      return unwrap(
        target!.inlineId !== undefined
          ? await client!.GET('/v1/sessions/{session_id}/items/{seq}/media/{index}/identified/{inline_id}', {
              params: { path: { session_id: sessionId, seq: target!.seq, index: target!.index, inline_id: target!.inlineId } },
              parseAs: 'blob',
            })
          : await client!.GET('/v1/sessions/{session_id}/items/{seq}/media/{index}', {
              params: { path: { session_id: sessionId, seq: target!.seq, index: target!.index } },
              parseAs: 'blob',
            }),
      )
    },
  })
}

const NONE: ReadonlySet<string> = new Set()

/** The gallery keys (`GalleryMedia.key`) of a session's pictures and videos that cannot show, as the query
 *  cache knows them once a thumbnail asked: any failed file or inline image, an old daemon's image by path,
 *  a shared file answered 404. The gallery leaves them out. Read from the cache; nothing is fetched here. */
export function useUnshownMedia(daemonId: string, sessionId: string, numbering?: string | null): ReadonlySet<string> {
  const cache = useQueryClient().getQueryCache()
  const snapshot = useCallback(() => {
    const keys: string[] = []
    for (const q of cache.findAll({ queryKey: daemonKey(daemonId) })) {
      const [, , what, session, ...rest] = q.queryKey as unknown[]
      if (session !== sessionId || !q.state.error) continue
      if (q.state.data !== undefined && isPassing(q.state.error)) continue // still shown, as it was
      if (what === 'media' && rest[0] === 'file') keys.push(`file:${String(rest[1])}`)
      else if (what === 'media' && rest[0] === 'inline') {
        if (rest[4] === (numbering ?? null))
          keys.push(`inline:${String(rest[1])}:${String(rest[2])}${rest[3] === null ? '' : ':' + String(rest[3])}`)
      } else if (what === 'image') keys.push(String(rest[0]))
      else if (what === 'shared' && isGone(q.state.error)) keys.push(`shared:${String(rest[0])}`)
    }
    return keys.sort().join('\n')
  }, [cache, daemonId, sessionId, numbering])
  const subscribe = useCallback((changed: () => void) => cache.subscribe(changed), [cache])
  const keys = useSyncExternalStore(subscribe, snapshot, snapshot)
  return useMemo(() => (keys ? new Set(keys.split('\n')) : NONE), [keys])
}

/** How far a session's items were read when its pictures were last asked for: the first and last item, and how many
 *  files those named. */
type Seen = { first: number; last: number; files: number }
const seenByClient = new WeakMap<QueryClient, Map<string, Seen>>()

function seenMapOf(client: QueryClient) {
  let map = seenByClient.get(client)
  if (!map) seenByClient.set(client, (map = new Map()))
  return map
}

const filesOf = (item: ConversationItem): string[] =>
  item.media?.length ? item.media.flatMap((m) => (m.source === 'file' && m.path ? [m.path] : [])) : (item.images ?? [])

/**
 * Asks again for a session's pictures that are files when a newer reply, or a newer item naming a file, arrives: an
 * agent often writes a picture again in place. The daemon sends only those that changed. Older items loaded later ask
 * for nothing; while an older part is shown (a search led there), `items` is undefined, and it waits. Videos are only marked, and asked for when next opened. Images in a tool's result never change. One
 * that could not show is asked for again if it is named again, or if the failure was passing.
 */
export function useRefreshFileMedia(daemonId: string | undefined, sessionId: string | undefined, items: ConversationItem[] | undefined) {
  const client = useQueryClient()
  useEffect(() => {
    if (!daemonId || !sessionId || !items?.length) return
    const seqs = items.map((item) => item.seq)
    const now: Seen = { first: Math.min(...seqs), last: Math.max(...seqs), files: items.flatMap(filesOf).length }
    const key = `${daemonId}\0${sessionId}`
    const seen = seenMapOf(client)
    const prev = seen.get(key)
    seen.set(key, now)
    if (!prev) return
    const restarted = now.last < prev.last // after a /clear, items count from the start again
    const since = restarted ? items : items.filter((item) => item.seq >= prev.first)
    const grew = since.flatMap(filesOf).length > prev.files // an item there already names one more (a reply being written)
    const newer = restarted || grew ? since : since.filter((item) => item.seq > prev.last)
    const named = new Set(newer.flatMap(filesOf))
    if (!restarted && !named.size && !newer.some((item) => item.kind === 'reply')) return
    const again = (videos: boolean) => (q: Query) => {
      const [scope, id, what, session, ...rest] = q.queryKey as unknown[]
      if (scope !== 'daemon' || id !== daemonId || session !== sessionId) return false
      const path = what === 'image' ? rest[0] : what === 'media' && rest[0] === 'file' ? rest[1] : undefined
      if (typeof path !== 'string' || isVideo(path) !== videos) return false
      return q.state.data !== undefined || !q.state.error || isPassing(q.state.error) || named.has(path)
    }
    void client.invalidateQueries({ predicate: again(false) })
    void client.invalidateQueries({ predicate: again(true), refetchType: 'none' })
  }, [client, daemonId, sessionId, items])
}
