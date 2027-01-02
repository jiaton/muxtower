import { create } from 'zustand'
import { createJSONStorage, persist } from 'zustand/middleware'
import { quoteOf, type Quote } from './quotes'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { onResume } from '@/lib/resume'
import { safeLocalStorage } from '@/lib/safe-storage'

export const FONT_SIZES = [10, 11, 12, 13, 14, 16, 18] as const
/** How many screens tall a fitted pane is: a full-screen program (Claude Code's fullscreen renderer)
 *  keeps no scrollback, so a taller pane is what lets it show more than one screen of output. */
export const SCREEN_HEIGHTS = [1, 2, 3, 4] as const

interface TerminalPrefs {
  fontSize: number
  /** Per session: fit the pane's width to this screen. Unset = the default for its source. */
  fit: Record<string, boolean>
  setFontSize: (size: number) => void
  setFit: (sessionId: string, fit: boolean) => void
  /** A fitted pane's height, in screens of this view (SCREEN_HEIGHTS). */
  screens: number
  setScreens: (screens: number) => void
}

export const useTerminalPrefs = create<TerminalPrefs>()(
  persist(
    (set) => ({
      fontSize: 12,
      fit: {},
      setFontSize: (fontSize) => set({ fontSize }),
      setFit: (sessionId, value) => set((s) => ({ fit: { ...s.fit, [sessionId]: value } })),
      screens: 2,
      setScreens: (screens) => set({ screens }),
    }),
    { name: 'muxtower.terminal', version: 1, merge: mergeWithDefaults },
  ),
)

/** Which draft a session's is, in `useDrafts`. */
export const draftKey = (daemonId: string, sessionId: string) => `${daemonId}/${sessionId}`

interface Drafts {
  /** Unsent messages, per session (`daemonId/sessionId`): kept through switching sessions, the phone
   *  closing the app, a reload. */
  drafts: Record<string, string>
  setDraft: (key: string, text: string) => void
  /** What each draft quotes (`quoteOf`), with a reply to each, apart from its text, in the order added. */
  quotes: Record<string, Quote[]>
  addQuote: (key: string, selected: string) => void
  setQuotes: (key: string, quotes: Quote[]) => void
  /** Puts a whole message in the box in place of the draft and its quotes (a code block as a `!`
   *  command, which runs only when it is the message alone), for the owner to read and send. */
  fill: (key: string, text: string) => void
  /** Per session, how many times it was filled (not kept): the box takes focus, cursor at the end. */
  filled: Record<string, number>
  /** Per session, the quote just replied to (not kept): its card opens, its own reply focused, on each Reply,
   *  even to a quote already there (`n` counts the Replies). */
  quoted: Record<string, { n: number; text: string }>
  /** Per session, how many times words were written into the box from outside (Live mode; not kept):
   *  the box shows it for a moment. */
  landed: Record<string, number>
  land: (key: string) => void
}

type Kept = Pick<Drafts, 'drafts' | 'quotes'>

const KEY = 'muxtower.drafts'
const VERSION = 2
let known: string | null = null // what is stored, as this window last wrote or read it
let unsaved = false // the last write failed: this window's drafts are ahead of what is stored
let taking = false // taking over what is stored: nothing to write

const storage = createJSONStorage<Kept>(() => ({
  ...safeLocalStorage,
  setItem: (name, text) => {
    if (taking) return
    try {
      localStorage.setItem(name, text)
      known = text
      unsaved = false
    } catch {
      unsaved = true // refused or full: they go on in this window
    }
  },
}))

/** Drafts as another version of the app kept them. 1: quotes were their text alone (no reply of their own). */
function migrate(old: unknown, version: number): Kept {
  const state = (old ?? {}) as { drafts?: Record<string, string>; quotes?: Record<string, (string | Quote)[]> }
  if (version >= VERSION) return state as Kept
  const quotes = Object.fromEntries(
    Object.entries(state.quotes ?? {}).map(([key, list]) => [key, list.map((q) => (typeof q === 'string' ? { text: q, reply: '' } : q))]),
  )
  return { ...state, quotes } as Kept
}

// Every window of this browser keeps the same drafts, and writes them whole: each change starts from what is stored now
// (`takeStored`), never from what this window last knew, which may be older than what was written in another one. The
// draft it changes is this window's, whole, its words and its quotes: of two edits of one draft the later wins.
export const useDrafts = create<Drafts>()(
  persist(
    (write, get) => {
      const set: typeof write = (change: Parameters<typeof write>[0]) => {
        takeStored()
        write(change)
      }
      /** A change of the draft `key`. */
      const edit = (key: string, change: (s: Drafts) => Partial<Drafts>) => {
        takeStored(key)
        write(change)
      }
      return {
        drafts: {},
        setDraft: (key, text) =>
          edit(key, (s) => {
            const drafts = { ...s.drafts, [key]: text }
            if (!text) delete drafts[key]
            return { drafts }
          }),
        quotes: {},
        addQuote: (key, selected) => {
          const text = quoteOf(selected)
          const quotes = get().quotes[key] ?? []
          if (text && !quotes.some((q) => q.text === text)) get().setQuotes(key, [...quotes, { text, reply: '' }])
          if (text) set((s) => ({ quoted: { ...s.quoted, [key]: { n: (s.quoted[key]?.n ?? 0) + 1, text } } }))
        },
        setQuotes: (key, list) =>
          edit(key, (s) => {
            const quotes = { ...s.quotes, [key]: list }
            if (!list.length) delete quotes[key]
            return { quotes }
          }),
        fill: (key, text) => {
          get().setQuotes(key, [])
          get().setDraft(key, text)
          set((s) => ({ filled: { ...s.filled, [key]: (s.filled[key] ?? 0) + 1 } }))
        },
        filled: {},
        quoted: {},
        landed: {},
        land: (key) => set((s) => ({ landed: { ...s.landed, [key]: (s.landed[key] ?? 0) + 1 } })),
      }
    },
    { name: KEY, version: VERSION, storage, merge: mergeWithDefaults, partialize: ({ drafts, quotes }) => ({ drafts, quotes }), migrate },
  ),
)

/** A session's page goes on as another's: what is typed for it and not sent goes along, its quotes too, unless something is
 *  typed there already. Its own draft stays as well. Not its attachments. */
export function carryDraft(from: string, to: string): void {
  const { drafts, quotes, setDraft, setQuotes } = useDrafts.getState()
  if (drafts[from] && !drafts[to]) setDraft(to, drafts[from])
  if (quotes[from]?.length && !quotes[to]?.length) setQuotes(to, quotes[from])
}

const isRecord = (value: unknown) => typeof value === 'object' && value !== null && !Array.isArray(value)

/** What is stored, where another window wrote it since; null: nothing new, or nothing this version can read. */
function storedSince(): Kept | null {
  const text = safeLocalStorage.getItem(KEY) as string | null
  if (text === null || text === known) return null // also a storage cleared by the browser: no draft was sent
  known = text
  try {
    const { state, version } = JSON.parse(text) as { state: unknown; version: number }
    if (version > VERSION) return null
    const kept = migrate(state, version)
    return isRecord(kept.drafts) && isRecord(kept.quotes) ? kept : null
  } catch {
    return null
  }
}

/** Takes over the drafts another window wrote, writing nothing; `but`: the draft this window is changing. */
function takeStored(but?: string) {
  if (unsaved) return
  const stored = storedSince()
  if (!stored) return
  const mine = useDrafts.getState()
  const drafts = { ...stored.drafts }
  // Quotes that are the same stay the same objects: their cards are not drawn again.
  const same = (key: string) => JSON.stringify(stored.quotes[key]) === JSON.stringify(mine.quotes[key])
  const quotes = Object.fromEntries(Object.entries(stored.quotes).map(([key, list]) => [key, same(key) ? mine.quotes[key]! : list]))
  if (but !== undefined) {
    delete drafts[but]
    delete quotes[but]
    if (mine.drafts[but]) drafts[but] = mine.drafts[but]
    if (mine.quotes[but]) quotes[but] = mine.quotes[but]
  }
  taking = true
  try {
    useDrafts.setState({ drafts, quotes })
  } finally {
    taking = false
  }
}

if (typeof window !== 'undefined') window.addEventListener('storage', (e) => e.key === KEY && takeStored())
onResume(() => takeStored()) // a frozen page is told of nothing meanwhile
