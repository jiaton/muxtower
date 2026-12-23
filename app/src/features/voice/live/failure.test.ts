import { expect, it } from 'vitest'
import { ApiError } from '@/lib/api/client'
import { failureOf, passing } from './failure'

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

it('what may pass is worth keeping: a rate limit, a daemon or provider out of reach; never a refusal', () => {
  for (const status of [429, 502, 503, 504]) expect(passing(new ApiError(status, 'x'))).toBe(true)
  for (const status of [400, 401, 409, 413, 500]) expect(passing(new ApiError(status, 'x'))).toBe(false)
  expect(passing(new TypeError('Failed to fetch'))).toBe(true)
  expect(passing(new Error('that daemon is gone'))).toBe(false)
})

it('a wait no rate limit has is none said', () => {
  const wait = (s: number) => failureOf(new ApiError(429, `Groq is rate limited; try again in ${s} s`, true, undefined, s), 0)
  expect(wait(86_400).retryAt).toBe(86_400_000)
  expect(wait(86_401)).toEqual({ message: 'Groq is rate limited', retryAt: null })
  expect(wait(1e13)).toEqual({ message: 'Groq is rate limited', retryAt: null })
})
