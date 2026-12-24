/** Markdown spells a space or a letter outside ASCII in an address as %20 and the like. */
export function unescaped(src: string): string {
  try {
    return decodeURIComponent(src)
  } catch {
    return src
  }
}
