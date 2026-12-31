// Whether a link in an agent's reply names a file of the session's machine, by the daemon's own rules
// (`daemon/src/muxtower/sessions/file_links.py`; `daemon/tests/file_links.json` is tested on both sides). The daemon
// decides: it finds the link in the reply again and works out the path by itself.

const LINK_CHARS = 4096
const SCHEME = /^[a-z][a-z0-9+.-]*:/i
/** `doc.md:12` is no scheme `doc.md`: only digits after the colon, and a dot before it (`tel:123` has none). */
const LINE_AFTER_NAME = /^[a-z][a-z0-9+-]*\.[a-z0-9+.-]*:[0-9]+(?::[0-9]+|-[0-9]+)?$/i
/** Control characters, line breaks and those that turn the text's direction: a name with one could deceive. */
const DECEIVING = /[\p{Cc}\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]/u
const STRAY_PERCENT = /%(?![0-9a-f]{2})/gi

/** The path a link names, decoded, as the reply has it; null: no file's (the web, another scheme, an anchor). Judged
 *  raw, in this order: its scheme, cut at its first `#`, then its `%XX` decoded once. */
export function filePath(link: string): string | null {
  if (link.length > LINK_CHARS) return null
  let raw = link.split('#', 1)[0]
  if (/^file:\/\/\//i.test(raw)) raw = raw.slice(7)
  else if (raw.startsWith('//') || (SCHEME.test(raw) && !LINE_AFTER_NAME.test(raw))) return null
  try {
    const path = decodeURIComponent(raw.replace(STRAY_PERCENT, '%25'))
    return path && !DECEIVING.test(path) ? path : null
  } catch {
    return null // bytes that are no text
  }
}
