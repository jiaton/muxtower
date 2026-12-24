import { useEffect, useState } from 'react'

/** A blob (a fetched file, or a File the owner picked) as a URL for <img> or <video>, revoked when the blob
 *  changes or the component goes. Made and revoked in one effect, so an effect run again (StrictMode, a
 *  remount) makes a new URL rather than leaving a revoked one in use; only a URL made for this blob is
 *  given, so nothing shows the previous file's URL for a render: except with `of`, what the blob is of, where
 *  the previous one of the same is given until the new one is there (a picture written again stays in place). */
export function useObjectUrl(blob: Blob | undefined, of?: string) {
  const [made, setMade] = useState<{ blob: Blob; url: string; of?: string } | null>(null)
  useEffect(() => {
    if (!blob) return
    const url = URL.createObjectURL(blob)
    setMade({ blob, url, of })
    return () => URL.revokeObjectURL(url)
  }, [blob, of])
  return blob && made && (made.blob === blob || (of !== undefined && made.of === of)) ? made.url : undefined
}
