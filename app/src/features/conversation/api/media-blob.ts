/** The blob to keep once a picture was asked for again: the one there already when the bytes are the same, so its
 *  URL stays and nothing on the page moves. */
export async function keptIfSame(had: Blob | undefined, got: Blob): Promise<Blob> {
  if (!had || had.size !== got.size || had.type !== got.type) return got
  const [a, b] = (await Promise.all([had.arrayBuffer(), got.arrayBuffer()])).map((bytes) => new Uint8Array(bytes)) as [
    Uint8Array,
    Uint8Array,
  ]
  // A plain loop: `every` calls a function per byte, and this runs on the main thread, for megabytes.
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return got
  return had
}
