import { useMatches } from '@tanstack/react-router'

/** The pages that open where a session would, and whose address says nothing of the list: Todo, Triggers. */
const PAGES: readonly string[] = ['/_sessions/inbox', '/_sessions/triggers']

/** One of them is open. A boolean (`select`), not the matches: every link that asks would draw again at each navigation
 *  otherwise (0.1.218's switch speed). */
export const usePageBesideList = (): boolean => useMatches({ select: (all) => all.some((m) => PAGES.includes(m.routeId)) })
