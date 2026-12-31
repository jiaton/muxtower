import { create } from 'zustand'

/** Why the owner's last mark on a session (`api/use-session-marks.ts`) could not be saved, to say once
 *  (`MarkFailedBanner`): it was set from a menu or a swipe, long closed by the time the answer comes. */
export const useMarkFailed = create<{ said: string | null; say: (said: string | null) => void }>()((set) => ({
  said: null,
  say: (said) => set({ said }),
}))
