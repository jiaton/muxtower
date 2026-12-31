import { ImageOff } from 'lucide-react'
import { createContext, useContext, useState, type ComponentProps, type ReactNode } from 'react'
import { unescaped } from '@/lib/unescaped'
import { ink, look } from './intents'

/** Draws a picture a text puts in place that is not on the web (`src` as the text has it), or `otherwise`,
 *  its name, when it cannot. A conversation knows its session's files; elsewhere there is none. */
export type PlacePicture = (src: string, otherwise: ReactNode) => ReactNode
export const PlacedPictures = createContext<PlacePicture | null>(null)
/** Whether a picture on the web is only named, never loaded: in a file, which may be anyone's. */
export const NoWebPictures = createContext(false)

const ON_THE_WEB = /^(?:https?:)?\/\//i

/** What a picture that cannot show is called: its description, else its file's name. */
function PictureName({ src, alt }: { src: string; alt?: string }) {
  return (
    <span className={`${look.panel} ${ink.meta} inline-flex max-w-full items-center gap-1.5 px-2 py-1 align-bottom`}>
      <ImageOff className="size-4 shrink-0" aria-hidden />
      <span className="truncate">{alt || unescaped(src).split('/').pop() || 'Picture'}</span>
    </span>
  )
}

function WebPicture({ src, alt, title }: { src: string; alt?: string; title?: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <PictureName src={src} alt={alt} />
  return (
    <img
      src={src}
      alt={alt ?? ''}
      title={title}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
      className="inline-block max-h-80 max-w-full object-contain"
    />
  )
}

/** Markdown's `![alt](src)`. One on the web loads from there; any other is a file of the agent's machine, which
 *  the app's own address does not have: never loaded by its path, but drawn by `PlacedPictures`, or named. */
export function MarkdownImage({ src, alt, title }: ComponentProps<'img'>) {
  const place = useContext(PlacedPictures)
  const noWeb = useContext(NoWebPictures)
  const at = typeof src === 'string' ? src : ''
  if (ON_THE_WEB.test(at) && !noWeb) return <WebPicture key={at} src={at} alt={alt} title={title} />
  const name = <PictureName src={at} alt={alt} />
  return place && at ? place(at, name) : name
}
