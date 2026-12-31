import { ImageOff, RotateCw } from 'lucide-react'
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { ImageViewer } from '@/components/ui/image-viewer'
import { VideoPlayer, VideoTile } from '@/components/ui/video'
import type { ConversationItem } from '@/lib/api/types'
import { useObjectUrl } from '@/lib/use-object-url'
import { useSessionImage } from '../api/use-session-image'
import { useRefreshFileMedia, useSessionMedia, useUnshownMedia, type MediaTarget } from '../api/use-session-media'
import { isGone, useSharedFile } from '../api/use-shared-file'
import { isExpired, withoutKeys, type GalleryMedia } from '../model/gallery'
import { isPassing, mediaProblem, PROBLEM_TEXT, type MediaProblem } from '../model/media-state'
import { Spinner } from '@/components/ui/indicators'
import { Button } from '@/components/ui/button'
import { ink, look } from '@/components/ui/intents'
import { cn } from '@/lib/cn'

const targetOf = (media: GalleryMedia, numbering?: string | null): MediaTarget | undefined =>
  media.from === 'file'
    ? { from: 'file', path: media.path }
    : media.from === 'inline'
      ? { from: 'inline', seq: media.seq, index: media.index, inlineId: media.inlineId, numbering }
      : undefined

/** The gallery keys that once showed on this page: a 404 for one of them later means it is gone, not that it
 *  never was (`mediaProblem`). */
const shownOnce = new Set<string>()

/** The numbering of the conversation around (`ConversationSource`): an inline image is known by its item's seq. */
const Numbering = createContext<string | null | undefined>(undefined)

/**
 * One picture's or video's file, as a URL for <img> or <video> (cached: a thumbnail and its large view load it
 * once): a file an item names or an image in a tool's result (`useSessionMedia`), an old daemon's image by
 * path, or a file an agent shared. `gone`: a shared file the daemon no longer keeps (expired, or a 404);
 * `problem`: why any other cannot show; `retry` asks again (its machine was away). Without
 * `fetch` (a video's tile) nothing is asked for: only what an earlier open found is read.
 */
function useMediaUrl(daemonId: string, sessionId: string, media: GalleryMedia, fetch = true) {
  const expired = media.from === 'shared' && isExpired(media.file)
  const image = useSessionImage(daemonId, sessionId, media.from === 'path' ? media.path : '', fetch && media.from === 'path')
  const shared = useSharedFile(daemonId, sessionId, media.from === 'shared' && !expired ? media.file : undefined, fetch)
  const numbering = useContext(Numbering)
  const target = targetOf(media, numbering)
  const of = target?.from === 'inline' && numbering ? `${numbering}/${media.key}` : media.key
  const ref = useSessionMedia(daemonId, sessionId, target, fetch)
  const query = media.from === 'path' ? image : media.from === 'shared' ? shared : ref
  // A video asked for again as it opens is waited for: swapped while it plays, it would start over.
  const url = useObjectUrl(media.kind === 'video' && query.isFetching ? undefined : query.data, of)
  // Asked again and its machine is away: what was shown stays.
  const failed = query.isError && !(query.data && isPassing(query.error))
  if (query.data) shownOnce.add(of)
  const why: MediaProblem | null = media.from !== 'shared' && failed ? mediaProblem(query.error, shownOnce.has(of)) : null
  // An old daemon answers 404 by path for a file that is gone, too: named as not available, never left out.
  const problem = media.from === 'path' && why === 'hidden' ? 'failed' : why
  return {
    url,
    failed,
    gone: expired || (media.from === 'shared' && isGone(shared.error)),
    problem,
    retry: () => void query.refetch(),
  }
}

/** A quiet word in place of a picture or video that cannot show (gone, too large, not one, on another machine),
 *  or that its machine is away, with Retry. */
function Problem({
  problem,
  onRetry,
  large = false,
}: {
  problem: Exclude<MediaProblem, 'hidden' | 'failed'>
  onRetry: () => void
  large?: boolean
}) {
  return (
    <span className={`${large ? '' : look.panel} ${ink.meta} flex flex-col items-center justify-center gap-1 px-3 py-2 text-center`}>
      <span className="flex items-center gap-1.5">
        <ImageOff className="size-4 shrink-0" aria-hidden />
        {PROBLEM_TEXT[problem]}
      </span>
      {problem === 'unreachable' ? (
        <Button size="xs" variant="ghost" onClick={onRetry}>
          <RotateCw aria-hidden /> Retry
        </Button>
      ) : null}
    </span>
  )
}

/** Every picture and video a conversation shows, in order, opened large one at a time (`ImageViewer`). */
const Gallery = createContext<((key: string) => void) | null>(null)

/** Around a conversation: its pictures and videos (`media`, all of them, in the order it shows them:
 *  `conversationMedia`) as one gallery, so any of them opens large and the others are a swipe or an arrow
 *  key away. */
export function ConversationGallery({
  daemonId,
  sessionId,
  numbering,
  media: all,
  latest,
  children,
}: {
  daemonId: string
  sessionId: string
  numbering?: string | null
  media: GalleryMedia[]
  /** The latest items, when they are what is shown: a newer one asks again for the pictures. */
  latest?: ConversationItem[]
  children: ReactNode
}) {
  useRefreshFileMedia(daemonId, sessionId, latest)
  // What cannot show (its thumbnail asked: gone, too large, not media, its machine away) does not count.
  const unshown = useUnshownMedia(daemonId, sessionId, numbering)
  const media = useMemo(() => withoutKeys(all, unshown), [all, unshown])
  const [index, setIndex] = useState<number | null>(null)
  const open = useCallback(
    (key: string) =>
      setIndex(
        Math.max(
          0,
          media.findIndex((m) => m.key === key),
        ),
      ),
    [media],
  )
  return (
    <Numbering.Provider value={numbering}>
      <Gallery.Provider value={open}>{children}</Gallery.Provider>
      <ImageViewer
        count={media.length}
        index={index}
        onIndexChange={setIndex}
        onClose={() => setIndex(null)}
        title={(i) => media[i]?.name ?? ''}
        description={(i) => media[i]?.description}
        slide={(i) => (media[i] ? <Large key={media[i].key} daemonId={daemonId} sessionId={sessionId} media={media[i]} /> : null)}
      />
    </Numbering.Provider>
  )
}

function Large({ daemonId, sessionId, media }: { daemonId: string; sessionId: string; media: GalleryMedia }) {
  const { url, failed, gone, problem, retry } = useMediaUrl(daemonId, sessionId, media)
  if (gone) return <p className={ink.meta}>Expired</p>
  if (problem && problem !== 'failed') return problem === 'hidden' ? null : <Problem problem={problem} onRetry={retry} large />
  if (!url) return failed ? <ImageOff className="size-6" aria-label={`${media.name} not available`} /> : <Spinner />
  if (media.kind === 'video') return <VideoPlayer src={url} label={media.name} />
  return <img src={url} alt={media.name} draggable={false} />
}

/** A picture or video small, opening large in its conversation's gallery when tapped. A picture loads with
 *  it (loading or failed, a placeholder that says so); a video is a tile (`VideoTile`) that loads nothing
 *  until opened, as it may be large. A shared file that is gone, `gone` instead (its item says "Expired"); one
 *  the daemon does not show, `hidden` instead: nothing, unless its place says its name. */
export function MediaThumb({
  daemonId,
  sessionId,
  media,
  gone: whenGone = null,
  hidden = null,
  small = false,
}: {
  daemonId: string
  sessionId: string
  media: GalleryMedia
  gone?: ReactNode
  hidden?: ReactNode
  /** A 64 px square, as a picture on its way is (`OutgoingThumb`). */
  small?: boolean
}) {
  const open = useContext(Gallery)
  const video = media.kind === 'video'
  const { url, failed, gone, problem, retry } = useMediaUrl(daemonId, sessionId, media, !video)
  if (gone) return whenGone
  if (problem && problem !== 'failed') return problem === 'hidden' ? hidden : <Problem problem={problem} onRetry={retry} />
  if (video)
    return (
      <Button
        variant="plain"
        title={media.description}
        aria-label={`Play ${media.name}`}
        className={`${look.panel} overflow-hidden`}
        onClick={() => open?.(media.key)}
      >
        <VideoTile name={media.name} className={small ? 'aspect-video h-16' : 'aspect-video h-36'} />
      </Button>
    )
  if (!url)
    return (
      <span
        className={cn(
          look.panel,
          ink.meta,
          'flex flex-col items-center justify-center gap-1 px-2 text-center',
          small ? 'size-16' : 'h-24 w-32',
        )}
        title={small ? media.name : undefined}
      >
        {failed ? <ImageOff className="size-4" aria-hidden /> : <Spinner />}
        <span className="w-full truncate">{failed ? `${media.name} not available` : media.name}</span>
      </span>
    )
  return (
    <Button variant="plain" title={media.description} className={`${look.panel} overflow-hidden`} onClick={() => open?.(media.key)}>
      <img src={url} alt={media.name} className={small ? 'block size-16 object-cover' : 'block max-h-48 max-w-full object-contain'} />
    </Button>
  )
}

/** The pictures and videos items show (`itemMedia`: their `media`, or an old daemon's `images`), small; one
 *  opens large when tapped, in its conversation's gallery (`ConversationGallery`), or on its own outside one. */
export function ConversationImages({
  daemonId,
  sessionId,
  media,
  sent = false,
}: {
  daemonId: string
  sessionId: string
  media: GalleryMedia[]
  /** Pictures the owner sent: small, on their side. */
  sent?: boolean
}) {
  const gallery = useContext(Gallery)
  if (!media.length) return null
  const thumbs = (
    <div className={sent ? 'flex max-w-full flex-wrap justify-end gap-1.5' : 'flex flex-wrap gap-2'}>
      {media.map((m) => (
        <MediaThumb key={m.key} daemonId={daemonId} sessionId={sessionId} media={m} small={sent} />
      ))}
    </div>
  )
  if (gallery) return thumbs
  return (
    <ConversationGallery daemonId={daemonId} sessionId={sessionId} media={media}>
      {thumbs}
    </ConversationGallery>
  )
}
