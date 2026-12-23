import { createDaemonClient, unwrap } from '@/lib/api/client'
import { useDaemonsStore } from '@/lib/daemons/store'
import { entryKey } from '@/features/sessions/model/facets'
import { languageOf } from './packs'
import { setMediaActions } from './media'
import { errorFields, logMedia } from './media-log'
import {
  findVoice,
  nothingSaid,
  noVoice,
  problemSaid,
  newAsk,
  readAll,
  sayFound,
  speak,
  stopSpeaking,
  useSpeech,
  type Trigger,
} from './speech'

/** How long Play waits for its summary: the hub's own summarizer call is cut at 90 s (Claude) or 120 s (Codex), and
 *  a request no answer comes to (a link that stalled) would leave Play asking for ever. Dropping it here does not
 *  stop the hub: the summary it makes is kept there. The next Play gets it at once once the hub has made it, and
 *  until then waits for that same call (`ListenService.latest`), never a second one. */
export const SUMMARY_MS = 45_000

/** Play: the summary of the latest reply of the session in front, said now: kept on the hub, or made there
 *  at once (one summarizer call) when that reply has none yet; the hub answers a kept one without a call.
 *  Asked for only when the hub has a voice to say it in. False when nothing is said; a reason said aloud
 *  when the summary cannot be made. */
export async function play(
  target: { daemonId: string; sessionId: string } | null,
  /** `trigger`: what asked; `current`: whether it is still wanted (`newAsk`, the caller's when it needs to know
   *  too): stopped, or something else asked for meanwhile, nothing is said; `found`: told what the hub answered. */
  {
    trigger,
    current = newAsk(),
    found: keep,
    failed,
  }: {
    trigger: Trigger
    current?: () => boolean
    found?: (f: { text: string; found: string; language?: string }) => void
    /** Told why it failed (the media log). */
    failed?: (error: unknown) => void
  },
): Promise<boolean> {
  if (!target) return false
  const key = entryKey(target.daemonId, target.sessionId)
  const daemon = useDaemonsStore.getState().daemons.find((d) => d.id === target.daemonId)
  if (!daemon) return false
  const about = { trigger, daemonId: target.daemonId }
  const voice = await findVoice(target.daemonId)
  if (!current()) return false
  if ('why' in voice) {
    failed?.(new Error(voice.why))
    noVoice(voice.why, about)
    return false
  }
  try {
    const found = unwrap(
      await createDaemonClient(daemon).POST('/v1/sessions/{session_id}/spoken', {
        params: { path: { session_id: target.sessionId } },
        signal: AbortSignal.timeout(SUMMARY_MS),
      }),
    )
    keep?.({ text: found.text, found: found.reply, language: found.language })
    if (!current()) return false
    return await sayFound(key, found, about)
  } catch (error) {
    failed?.(error)
    if (!current()) return false
    // The hub says why in a word (unavailable, limit, failed): said in the language of what is there.
    const language = languageOf(useSpeech.getState().front?.reply ?? '')
    await speak(problemSaid(error instanceof Error ? error.message : 'failed', language), { ...about, language })
    return false
  }
}

/** The summary Play last said per session (`entryKey`), and of which reply (`last_message`): said again
 *  as it is while that reply is still the latest, without asking the hub. */
const said = new Map<string, { reply: string; text: string; found: string; language?: string }>()

let header: (() => boolean) | null = null // the last Play from the header, until it is done

/** Play from the session's header, Live on or off: the summary of `reply` (the session's latest), said in
 *  the hub's voice, with the caption and the media controls. Made only
 *  now, on this press: the one already said for this same reply is said again without asking; else the
 *  hub's kept one, or made there (`play`). A tap while it asks or speaks stops it (`stopSpeaking`). */
export async function playSession(session: { daemonId: string; sessionId: string; name: string; reply: string }): Promise<boolean> {
  const { daemonId, sessionId, name, reply } = session
  const key = entryKey(daemonId, sessionId)
  const current = newAsk()
  header = current
  useSpeech.setState({ front: { key, daemonId, sessionId, name, reply }, asking: key })
  const kept = said.get(key)
  try {
    if (kept && kept.reply === reply) {
      return await sayFound(key, { ...kept, reply: kept.found }, { trigger: 'play', daemonId })
    }
    return await play({ daemonId, sessionId }, { trigger: 'play', current, found: (f) => said.set(key, { ...f, reply }) })
  } finally {
    if (header === current) useSpeech.setState({ asking: null })
  }
}

/** The session in front, as Play needs it. */
function frontTarget() {
  const front = useSpeech.getState().front
  return front?.daemonId && front.sessionId ? { daemonId: front.daemonId, sessionId: front.sessionId } : null
}

let media: (() => boolean) | null = null // a media button's Play, until its summary came

/** A media button's Play: the latest summary of the session in front, or, when there is nothing to play,
 *  said so briefly ("Nothing to read yet"); a failure is said too (`play`). Never silent. */
async function playFromMedia(): Promise<string> {
  const target = frontTarget()
  if (!target) return nothingNow('no session in front')
  if (!useDaemonsStore.getState().daemons.some((d) => d.id === target.daemonId)) return nothingNow('no daemon')
  const current = newAsk()
  media = current
  let why: unknown = null
  try {
    const ok = await play(target, { trigger: 'media-key', current, failed: (e) => (why = e) })
    if (ok) return 'played'
    if (why) {
      logMedia('play-failed', errorFields(why))
      return `failed: ${errorFields(why).message}`
    }
    return current() ? 'nothing' : 'stopped meanwhile'
  } finally {
    if (media === current) media = null
  }
}

function nothingNow(why: string): string {
  void speak(nothingSaid(useSpeech.getState().front?.reply ?? ''), { trigger: 'media-key' })
  return `nothing: ${why}`
}

// The phone's media controls (lock screen, a car's steering wheel): play/pause (stop what is said, else
// play its summary), stop, read it all, play it again.
setMediaActions({
  toggle: () => {
    if (useSpeech.getState().speaking || media?.()) {
      stopSpeaking()
      return 'stopped'
    }
    return playFromMedia()
  },
  stop: () => {
    stopSpeaking()
    return 'stopped'
  },
  next: () => (readAll('media-key') ? 'read all' : nothingNow('no reply')),
  previous: () => playFromMedia(),
})
