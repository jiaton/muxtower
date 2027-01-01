import type { ReactNode } from 'react'
import { useFollowSessions } from '../api/use-follow-sessions'

/** What the app's root does beside every page: reads the triggers for it. */
export function WithTriggers({ children }: { children: ReactNode }) {
  useFollowSessions()
  return children
}
