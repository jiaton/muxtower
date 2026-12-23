import { expect, it } from 'vitest'
import { ApiError } from '@/lib/api/client'
import { failureOf } from './failure'

it("a provider's rate limit: its name as the daemon says it, the wait as a time to count down to", () => {
  const limited = new ApiError(429, 'Groq is rate limited; try again in 12 s', true, undefined, 12)
  expect(failureOf(limited, 1000)).toEqual({ message: 'Groq is rate limited', retryAt: 13_000 })
  expect(failureOf(new ApiError(429, 'Groq is rate limited'), 1000)).toEqual({ message: 'Groq is rate limited', retryAt: null })
})

it('anything else: why, as the microphone button says it', () => {
  expect(failureOf(new TypeError('Failed to fetch'))).toEqual({
    message: 'Transcription failed: the daemon could not be reached',
    retryAt: null,
  })
  expect(failureOf(new ApiError(429, undefined)).message).toBe('Transcription failed: something in front of the daemon answered 429')
})
