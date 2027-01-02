import { useLocation } from '@tanstack/react-router'

/** The request a list's "Open to review" opened its session for (`promptIdOf`), and when: another tap is another one. In the
 *  history's state, not in the address: what it asks is nobody else's to read there. */
export interface Review {
  prompt: string
  at: number
}

declare module '@tanstack/react-router' {
  interface HistoryState {
    review?: Review
  }
}

export const useReview = (): Review | null => useLocation({ select: (l) => l.state.review ?? null })
