import { ApiError } from '@/lib/api/client'

/** Why the recording did not become words: the daemon's reason, or that it could not be reached. */
export function failed(error: Error) {
  const reason =
    error instanceof TypeError
      ? 'the daemon could not be reached'
      : error instanceof ApiError && error.message.startsWith('request failed')
        ? `something in front of the daemon answered ${error.status}`
        : error.message
  return `Transcription failed: ${reason}`
}
