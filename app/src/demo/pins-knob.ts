import type { Session } from '@/lib/api/types'

/** `?pins`: seven sessions of five projects are pinned, two PMs of one name among them (the session tabs: e2e, pictures). */
const PINNED: Record<string, Partial<Session>> = {
  pm: { name: 'PM' },
  'laptop~web-pm': { name: 'PM' },
  lead: {},
  'bill-lead': {},
  'laptop~mobile-push': {},
  'web-app': {},
  'nightly-train': {},
}

const KEY = 'muxtower.demo-pins'

/** Pins and unpins of this browser: the demo's storage is emptied at each visit, unless the URL has `?keep` (`reset.ts`). */
const kept = (): Record<string, boolean> => {
  try {
    return JSON.parse(localStorage.getItem(KEY) ?? '{}') as Record<string, boolean>
  } catch {
    return {}
  }
}

export function keepPin(id: string, pinned: boolean) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...kept(), [id]: pinned }))
  } catch {
    // Storage is blocked: for this visit only.
  }
}

/** What a session starts with here: as `?pins` has it, then as this browser left it. */
export function pinsKnob(query: URLSearchParams, id: string): Partial<Session> {
  const own = query.has('pins') ? PINNED[id] : undefined
  const left = kept()[id]
  return { ...(own && { ...own, pinned: true }), ...(left !== undefined && { pinned: left }) }
}
