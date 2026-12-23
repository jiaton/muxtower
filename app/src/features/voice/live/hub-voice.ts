import { createDaemonClient, unwrap } from '@/lib/api/client'
import { useDaemonsStore } from '@/lib/daemons/store'
import { daemonKey, queryClient } from '@/lib/query'

const ANSWER_MS = 3000 // the voice's status, or a piece's audio: at most this long coming
const STATUS_MS = 60_000
/** Its status is asked for offline too, and fails then: the default would hold the question until the network is
 *  back, and what waited for it would be said long after. All who ask share one fetch, so all say so. */
export const VOICE_NETWORK = 'always'

/** Why there is no voice: the hub's own reasons (`tts/service.py`: off, key, cap, quota, failed), it did not
 *  answer (unreachable), or this browser would not play the sound (unplayed). */
export type NoVoice = 'off' | 'key' | 'cap' | 'quota' | 'failed' | 'unreachable' | 'unplayed'
const HUB_SAYS: readonly string[] = ['off', 'key', 'cap', 'quota']
const reason = (why: unknown): NoVoice => (HUB_SAYS.includes(String(why)) ? (why as NoVoice) : 'failed')

/** A piece the hub gave no audio for. */
export class VoiceError extends Error {
  readonly why: NoVoice
  constructor(why: NoVoice) {
    super(why)
    this.why = why
  }
}

/** A piece's audio, made on the hub (mp3); a `VoiceError` when it gives none. */
export type HubVoice = (text: string, language: string) => Promise<Blob>
export type FoundVoice = { say: HubVoice } | { why: NoVoice }

/** The hub's voice as it stands (`GET /v1/tts`), under one key for all who ask: Read aloud, its toggle and
 *  Settings › Voice. A failed check is not kept: the next one asks again. */
export const voiceStatusKey = (daemonId: string) => daemonKey(daemonId, 'tts')
export async function fetchVoiceStatus(daemonId: string) {
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === daemonId)
  if (!daemon) throw new Error('that daemon is gone')
  return unwrap(await createDaemonClient(daemon).GET('/v1/tts', { signal: AbortSignal.timeout(ANSWER_MS) }))
}

/** Why a status means no voice; null when there is one. */
export const noVoiceOf = (status: { available: boolean; why_not?: string | null }): NoVoice | null =>
  status.available ? null : reason(status.why_not ?? 'off')

/** Why the hub says it has no voice, which lasts (off, no key, over its cap or Azure's quota); null while it has
 *  one, has not said, or a check just failed. */
export function voiceOut(daemonId: string | undefined): NoVoice | null {
  const status = daemonId && queryClient.getQueryData<Awaited<ReturnType<typeof fetchVoiceStatus>>>(voiceStatusKey(daemonId))
  const why = status ? noVoiceOf(status) : null
  return why && HUB_SAYS.includes(why) ? why : null
}

/** `promise`, or a failure once `ms` have passed, whatever holds it. */
function within<T>(promise: Promise<T>, ms: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout>
  const late = new Promise<never>((_, reject) => (timer = setTimeout(() => reject(new Error('too late')), ms)))
  return Promise.race([promise, late]).finally(() => clearTimeout(timer))
}

/**
 * The only voice Read aloud has (`tts/`: made on the hub `daemonId`), or why there is none: never the
 * browser's own. Waits for the hub to say (three seconds at most); a voice it has is believed for a minute,
 * none is asked about again each time, as it may just have been set up.
 */
export async function hubVoiceFor(daemonId: string | null): Promise<FoundVoice> {
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === daemonId)
  if (!daemon) return { why: 'unreachable' }
  try {
    const asked = queryClient.fetchQuery({
      queryKey: voiceStatusKey(daemon.id),
      queryFn: () => fetchVoiceStatus(daemon.id),
      retry: false,
      networkMode: VOICE_NETWORK,
      staleTime: (query) => (query.state.data?.available ? STATUS_MS : 0),
    })
    const status = await within(asked, ANSWER_MS)
    const why = noVoiceOf(status)
    if (why) return { why }
  } catch {
    return { why: 'unreachable' }
  }
  return {
    say: async (text, language) => {
      const res = await createDaemonClient(daemon)
        .POST('/v1/tts', { body: { text, language }, parseAs: 'blob', signal: AbortSignal.timeout(ANSWER_MS) })
        .catch(() => null)
      if (res?.data) return res.data as Blob
      const why = res ? reason((res.error as { detail?: unknown } | undefined)?.detail) : 'unreachable'
      // It has just said the voice is not there: whoever shows its status asks again.
      if (HUB_SAYS.includes(why)) void queryClient.invalidateQueries({ queryKey: voiceStatusKey(daemon.id) })
      throw new VoiceError(why)
    },
  }
}
