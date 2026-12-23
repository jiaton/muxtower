import { SetupGuide } from '@/components/setup-guide'
import { VOICE_SETTING } from '../api/use-no-voice'
import type { NoVoice } from '../live/hub-voice'
import { dismissTrouble, useSpeech } from '../live/speech'

/** Why nothing is read aloud, and whether a setting changes it. */
const WHY: Record<NoVoice, { says: string; set?: true }> = {
  off: { says: 'Read aloud needs a voice, and none is set up on the hub.', set: true },
  key: { says: "The hub's voice has no key, or its key was refused.", set: true },
  cap: { says: "This month's cap for the hub's voice is reached.", set: true },
  quota: { says: "The voice provider's quota is used up for now.", set: true },
  unreachable: { says: 'The hub did not answer, so nothing is read aloud. Try again.' },
  failed: { says: 'The hub could not make the voice. Try again.' },
  unplayed: { says: 'This browser would not play the sound. Try again.' },
}

/** Why what was asked for is not read aloud, with the way to the voice's setting. */
export function VoiceGuide() {
  const trouble = useSpeech((s) => s.trouble)
  if (!trouble) return null
  const { says, set } = WHY[trouble.why]
  return (
    <SetupGuide place={set ? { category: 'voice', setting: VOICE_SETTING } : undefined} onDismiss={dismissTrouble}>
      {says}
    </SetupGuide>
  )
}
