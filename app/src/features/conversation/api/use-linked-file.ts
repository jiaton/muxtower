import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { ApiError, unwrap } from '@/lib/api/client'
import type { LinkedFile } from '@/lib/api/types'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { saveBlob } from '@/lib/save-blob'

/** A link of an agent's reply, as the reply has it. `opened`: which tap it was, so that each one asks anew. */
export interface FileLink {
  daemonId: string
  sessionId: string
  seq: number
  link: string
  opened: number
}

export interface LinkedContent {
  blob: Blob
  /** what a text or Markdown file says */
  text?: string
}

type Client = NonNullable<ReturnType<typeof useDaemonClient>>

const NOT_WHOLE = 'The file did not arrive whole: the connection broke, or the file changed.'

async function fetchContent(client: Client, at: FileLink, file: LinkedFile, signal: AbortSignal): Promise<Blob> {
  const answer = await client.POST('/v1/sessions/{session_id}/items/{seq}/file/content', {
    params: { path: { session_id: at.sessionId, seq: at.seq } },
    body: { link: at.link, tag: file.tag },
    parseAs: 'blob',
    signal,
  })
  const blob = unwrap(answer)
  // One that got shorter or was replaced is sent short. (Packed on its way, the length is the packed one's.)
  const { headers } = answer.response
  const length = headers.get('Content-Length')
  if (length !== null && !headers.has('Content-Encoding') && blob.size !== Number(length)) throw new Error(NOT_WHOLE)
  return blob
}

/** What is kept of a file is gone as it closes: `gcTime` 0; and it is asked for once, by the tap. */
const ONCE = { gcTime: 0, staleTime: Infinity, retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false } as const

/** What the file is: its real path, size and kind; nothing of its content. */
export function useLinkedFile(at: FileLink) {
  const client = useDaemonClient(at.daemonId)
  return useQuery({
    ...ONCE,
    queryKey: daemonKey(at.daemonId, 'linked', at.sessionId, at.seq, at.link, at.opened),
    enabled: client !== null,
    queryFn: async ({ signal }) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/items/{seq}/file', {
          params: { path: { session_id: at.sessionId, seq: at.seq } },
          body: { link: at.link },
          signal,
        }),
      ),
  })
}

/** Its content, to show it: asked for only once `file` is given. Closing stops it. */
export function useLinkedContent(at: FileLink, file: LinkedFile | undefined) {
  const client = useDaemonClient(at.daemonId)
  return useQuery<LinkedContent>({
    ...ONCE,
    queryKey: daemonKey(at.daemonId, 'linked', at.sessionId, at.seq, at.link, at.opened, 'content', file?.tag),
    enabled: client !== null && file !== undefined,
    queryFn: async ({ signal }) => {
      const blob = await fetchContent(client!, at, file!, signal)
      if (file!.kind === 'text' || file!.kind === 'markdown') return { blob, text: await blob.text() }
      return { blob: new Blob([blob], { type: file!.media_type ?? '' }) }
    },
  })
}

/** Saves the file under its name (`saveBlob`), never opened in the app. Closing stops it. */
export function useDownloadLinked(at: FileLink) {
  const client = useDaemonClient(at.daemonId)
  const closing = useRef<AbortController | null>(null)
  useEffect(() => () => closing.current?.abort(), [])
  return useMutation({
    mutationFn: async (file: LinkedFile) => {
      if (!client) throw new Error('This daemon is not paired here')
      closing.current = new AbortController()
      const blob = await fetchContent(client, at, file, closing.current.signal)
      if (!closing.current.signal.aborted) saveBlob(blob, file.name)
    },
  })
}

/** Why a file did not open, in words: the daemon's own are written for the owner. */
export const linkedProblem = (error: Error) =>
  error instanceof ApiError || error.message === NOT_WHOLE ? error.message : 'The file could not be loaded: the connection broke.'

/** Whether asking again may help: its machine was away, too much at once, it changed, the connection. */
export const mayRetry = (error: Error) => !(error instanceof ApiError) || error.status === 409 || error.status >= 500
