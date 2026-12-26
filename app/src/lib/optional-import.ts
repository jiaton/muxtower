/** Code the page does without when it does not load. The recovery script (`index.html`) reloads the page for any
 *  chunk that fails, but for the errors kept here: compared by identity, as Safari can leave the URL out. */
declare global {
  interface Window {
    optionalImports?: Set<{ error?: unknown }>
  }
}

/** Its chunks' preloads can be reported failed just after the import is. */
const SETTLE_MS = 1000

/** What `load` imports, or null where it fails: never a reload, never an error. */
export async function optionalImport<T>(load: () => Promise<T>): Promise<T | null> {
  const pending: { error?: unknown } = {}
  const all = (window.optionalImports ??= new Set())
  all.add(pending)
  try {
    return await load()
  } catch (error) {
    pending.error = error
    return null
  } finally {
    setTimeout(() => all.delete(pending), SETTLE_MS)
  }
}
