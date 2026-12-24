import { saveBlob } from '@/lib/save-blob'

const EXTENSION: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/webp': 'webp',
  'image/gif': 'gif',
  'image/avif': 'avif',
  'image/svg+xml': 'svg',
}

const KNOWN_EXTENSION = /\.(?:png|jpe?g|webp|gif|avif|svg|bmp|ico)$/i

/** The name a picture called `title` is saved under: the last part of a path alone, with nothing in it a file system
 *  refuses or that hides what it is (control and direction characters), and the type's extension when it has none. */
export function imageFilename(title: string, type: string): string {
  const base = title
    .replace(/[\p{Cc}\p{Cf}]/gu, '')
    .split(/[/\\]/)
    .map((part) => part.trim().replace(/^\.+/, ''))
    .filter(Boolean)
    .at(-1)
    ?.replace(/[:*?"<>|]+/g, '-')
  const name = base || 'image'
  const extension = EXTENSION[type]
  return KNOWN_EXTENSION.test(name) || !extension ? name : `${name}.${extension}`
}

/** The picture `img` shows, as a file; null when it cannot be read. Read before the tap that saves it: the Share
 *  Sheet opens only straight from a tap. */
export async function imageFile(img: HTMLImageElement, title: string): Promise<File | null> {
  try {
    const response = await fetch(img.src)
    if (!response.ok) return null
    const blob = await response.blob()
    const type = blob.type.split(';')[0]!.trim().toLowerCase()
    return new File([blob], imageFilename(title || img.alt, type), { type })
  } catch {
    return null
  }
}

/** An iPhone or iPad (which calls itself a Mac, but has a touch screen): its Share Sheet saves into Photos, where a
 *  download would go to Files. */
const appleTouch = () => navigator.maxTouchPoints > 0 && /iPhone|iPad|iPod|Macintosh/.test(navigator.userAgent)

/** Saves a picture: through the Share Sheet on an iPhone or iPad, a download elsewhere (`saveBlob`). Its address is
 *  never opened: an SVG opened there would run as the app. */
export async function saveImage(file: File): Promise<void> {
  if (appleTouch() && navigator.canShare?.({ files: [file] })) {
    try {
      return await navigator.share({ files: [file] })
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return // the Share Sheet was closed
    }
  }
  saveBlob(file, file.name)
}
