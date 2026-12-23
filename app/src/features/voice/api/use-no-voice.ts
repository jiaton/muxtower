import { useQuery } from '@tanstack/react-query'
import { fetchVoiceStatus, noVoiceOf, VOICE_NETWORK, voiceStatusKey, type NoVoice } from '../live/hub-voice'

/** The hub setting that gives Read aloud its voice. */
export const VOICE_SETTING = 'tts.provider'

const AGAIN_MS = 60_000 // no voice: it may be back (Azure's rate limit, a key put right), so asked again

/** Why the hub has no voice for Read aloud; null when it has one, or until it says (asked while `on`, and again
 *  each minute while there is none). */
export function useNoVoice(daemonId: string | undefined, on = true): NoVoice | null {
  const status = useQuery({
    queryKey: voiceStatusKey(daemonId ?? ''),
    queryFn: () => fetchVoiceStatus(daemonId!),
    retry: false,
    enabled: on && !!daemonId,
    networkMode: VOICE_NETWORK,
    staleTime: AGAIN_MS,
    refetchInterval: (query) => (query.state.data && noVoiceOf(query.state.data) ? AGAIN_MS : false),
  })
  return status.data ? noVoiceOf(status.data) : null
}
