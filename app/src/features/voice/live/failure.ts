import { ApiError } from '@/lib/api/client'
import { failed } from '../api/failed'
import type { Target } from './pipeline'

/** Why what was said did not become words, and from when it is worth asking again (ms; null: any time). */
export interface Failure {
  message: string
  retryAt: number | null
  /** What was said, kept to send again (`clip.ts`); null: nothing is. */
  kept: { ms: number; target: Target } | null
  /** More was said than there was room to keep. */
  missed: boolean
  /** Some (or all) of what was kept was let go: kept for KEEP_MS already. */
  expired: boolean
  retrying: boolean
}

/** Whether sending the same speech again may work: the rate is limited, or the daemon or its provider could not be
 *  reached (503; a proxy's own 502 or 504 too). Not one refused for what it is. */
export function passing(error: unknown): boolean {
  if (error instanceof ApiError) return error.status === 429 || error.status > 500
  return error instanceof TypeError // fetch: no answer at all
}

export function failureOf(error: unknown, now = Date.now()): Pick<Failure, 'message' | 'retryAt'> {
  const told = error instanceof Error ? error : new Error(String(error))
  // The daemon's own words name the provider ("Groq is rate limited; try again in 12 s"): the wait is counted
  // down here instead of read out as it was.
  if (told instanceof ApiError && told.status === 429 && !told.message.startsWith('request failed'))
    return {
      message: told.message.replace(/; try again in \d+ s$/, ''),
      retryAt: told.retryAfter === undefined ? null : now + told.retryAfter * 1000,
    }
  return { message: failed(told).replace(/\.$/, ''), retryAt: null }
}
