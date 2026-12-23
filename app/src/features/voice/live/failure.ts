import { ApiError } from '@/lib/api/client'
import { failed } from '../api/failed'

/** Why what was said did not become words, and from when it is worth asking again (ms; null: any time). */
export interface Failure {
  message: string
  retryAt: number | null
}

export function failureOf(error: unknown, now = Date.now()): Failure {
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
