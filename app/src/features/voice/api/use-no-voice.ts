import { useQuery } from '@tanstack/react-query'
import { fetchVoiceStatus, noVoiceOf, voiceStatusKey, type NoVoice } from '../live/hub-voice'

/** The hub setting that gives Read aloud its voice. */
export const VOICE_SETTING = 'tts.provider'

/** Why the hub has no voice for Read aloud; null when it has one, or until it says (asked while `on`). */
export function useNoVoice(daemonId: string | undefined, on = true): NoVoice | null {
  const status = useQuery({
    queryKey: voiceStatusKey(daemonId ?? ''),
    queryFn: () => fetchVoiceStatus(daemonId!),
    retry: false,
    enabled: on && !!daemonId,
    staleTime: 60_000,
  })
  return status.data ? noVoiceOf(status.data) : null
}
