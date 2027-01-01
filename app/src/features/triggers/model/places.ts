import type { RuntimeInfo, Session, Timers } from '@/lib/api/types'

/** Its timers can do more than go into a session as it is: a fresh start first, a new session each time, only a push;
 *  and the concierge can set some for others. */
export const hasPlaces = (timers: Pick<Timers, 'level'> | null | undefined) => (timers?.level ?? 1) >= 2

/** Its triggers can go by what sessions do. */
export const hasEvents = (timers: Pick<Timers, 'level'> | null | undefined) => (timers?.level ?? 1) >= 3

/** Each session it goes into can start fresh. */
export const canStartFresh = (found: readonly Session[]) => found.length > 0 && found.every((s) => s.capabilities.fresh_start)

/** What the form says at once of the mode its new sessions run in. `above`: known to be more than the owner's default there;
 *  `stands`: shown as a warning. */
export interface ModeNote {
  label: string
  above: boolean
  stands: boolean
}

/** `runtime`: as the chosen machine has it; `known`: false where it is another machine's, so that the default there is not
 *  known. A runtime lists its modes from the least permissive up, and the agent's own settings ("agent") have no place in
 *  that list. Null: nothing to say, it is the default or below. Where the default is not known, the mode is named without
 *  comparing. */
export function modeNote(
  runtime: Pick<RuntimeInfo, 'permission_modes' | 'default_mode'> | undefined,
  known: boolean,
  mode: string,
): ModeNote | null {
  const modes = runtime?.permission_modes ?? []
  const chosen = modes.findIndex((m) => m.id === mode)
  if (chosen < 0) return null
  const { label, dangerous } = modes[chosen]!
  const usual = known ? modes.findIndex((m) => m.id === runtime!.default_mode) : -1
  if (usual < 0) return { label, above: false, stands: dangerous }
  return chosen > usual ? { label, above: true, stands: true } : null
}
