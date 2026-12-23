import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '@/lib/api/client'
import { KEEP_MS, MAX_CLIP_BYTES, wavOf } from './clip'
import { LivePipeline, type Ask, type Heard, type Target } from './pipeline'

const A: Target = { daemonId: 'd', sessionId: 'a' }
const B: Target = { daemonId: 'd', sessionId: 'b' }
const limited = (wait?: number) => new ApiError(429, 'Groq is rate limited', true, undefined, wait)

beforeEach(() => void vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] }))
afterEach(() => void vi.useRealTimers())

/** Each upload is answered as `answer` says then: words, or a failure. What was sent is kept as its bytes. */
function setup() {
  const s = { answer: limited() as Error | string | Promise<string>, sent: [] as { to: Target; pcm: number[]; ask: Ask }[] }
  const did: string[] = []
  const heard: Heard[] = []
  const live = new LivePipeline({
    transcribe: async (to, audio, ask) => {
      s.sent.push({ to, ask, pcm: [...new Uint8Array(await audio.arrayBuffer()).slice(44)] })
      if (s.answer instanceof Error) throw s.answer
      return { text: await s.answer, language: null }
    },
    ops: () => ({
      append: (t, text) => did.push(`${t.sessionId}: ${text}`),
      clear: () => did.push('clear'),
      undo: () => (did.push('undo'), true),
      send: () => (did.push('send'), 'sent'),
    }),
    cue: () => {},
    heard: (h) => heard.push(h),
  })
  const say = (bytes: number[] | Uint8Array<ArrayBuffer>, target = A, ms = 4000) =>
    live.segment({ target, audio: wavOf([Uint8Array.from(bytes)]), ms })
  return { live, s, did, heard, say }
}

it('pieces that fail in a row join, in the order said; Retry writes them in their session once, and lets them go', async () => {
  const { live, s, did, say } = setup()
  await Promise.all([say([1, 2]), say([3, 4])])
  expect(live.failure).toMatchObject({ message: 'Groq is rate limited', kept: { ms: 8000, target: A } })
  s.answer = 'fix the login test'
  await live.retry()
  expect(s.sent.at(-1)).toEqual({ to: A, ask: {}, pcm: [1, 2, 3, 4] })
  expect(did).toEqual(['a: fix the login test'])
  expect(live.failure).toBeNull()
  await live.retry()
  expect(s.sent).toHaveLength(3) // nothing left to send
})

it('Retry waits for the provider, and one that fails again keeps the speech', async () => {
  const { live, s, say } = setup()
  s.answer = limited(12)
  await say([1, 2])
  await live.retry()
  expect(s.sent).toHaveLength(1)
  vi.advanceTimersByTime(12_000)
  s.answer = new ApiError(503, 'cannot reach groq')
  await live.retry()
  expect(s.sent).toHaveLength(2)
  expect(live.failure).toMatchObject({ message: 'Transcription failed: cannot reach groq', retrying: false, kept: { ms: 4000 } })
  s.answer = new ApiError(400, 'recording too long') // never going to work: let go
  await live.retry()
  expect(live.failure).toMatchObject({ message: 'Transcription failed: recording too long', kept: null })
})

it('kept speech never acts: a trailing "send" is left out, a command alone does nothing', async () => {
  const { live, s, did, heard, say } = setup()
  await say([1, 2])
  s.answer = 'deploy it and send'
  await live.retry()
  expect(did).toEqual(['a: deploy it'])
  for (const word of ['Send.', 'clear', 'undo', 'pause']) {
    s.answer = limited()
    await say([1, 2], A, 500)
    s.answer = word
    await live.retry()
    expect(heard.at(-1)).toEqual({ kind: 'ignored', why: 'only a command' })
  }
  expect(did).toEqual(['a: deploy it'])
  expect(live.state).toBe('listening')
})

it('kept for five minutes at most, each piece from when it failed', async () => {
  const { live, s, did, say } = setup()
  await say([1, 2])
  vi.advanceTimersByTime(KEEP_MS - 1000)
  await say([3, 4])
  vi.advanceTimersByTime(1000)
  expect(live.failure).toMatchObject({ expired: true, kept: { ms: 4000 } })
  s.answer = 'the second'
  await live.retry()
  expect(s.sent.at(-1)!.pcm).toEqual([3, 4])
  expect(did).toEqual(['a: the second'])
  s.answer = limited(3600) // longer than speech is kept
  await say([5, 6])
  vi.advanceTimersByTime(KEEP_MS)
  expect(live.failure).toMatchObject({ expired: true, kept: null })
})

it('one request of audio at most: what no longer fits is not kept, and it says so', async () => {
  const { live, s, say } = setup()
  await say(new Uint8Array(MAX_CLIP_BYTES - 2))
  await say([1, 2])
  expect(live.failure).toMatchObject({ missed: false, kept: { ms: 8000 } })
  await say([3, 4])
  expect(live.failure).toMatchObject({ missed: true, kept: { ms: 8000 } })
  s.answer = 'long'
  await live.retry()
  expect(s.sent.at(-1)!.pcm).toHaveLength(MAX_CLIP_BYTES)
})

it('one clip: a failure in another session takes its place; a refusal keeps nothing', async () => {
  const { live, s, say } = setup()
  s.answer = new ApiError(400, 'recording too long')
  await say([1, 2])
  expect(live.failure).toMatchObject({ kept: null })
  s.answer = limited()
  await say([1, 2])
  await say([3, 4], B)
  expect(live.failure).toMatchObject({ kept: { ms: 4000, target: B } })
})

it('what is said and transcribed meanwhile leaves the speech kept, with nothing to wait for', async () => {
  const { live, s, did, say } = setup()
  s.answer = limited(60)
  await say([1, 2])
  s.answer = 'later words'
  await say([3, 4])
  expect(did).toEqual(['a: later words'])
  expect(live.failure).toMatchObject({ retryAt: null, kept: { ms: 4000 } })
})

it('dropped, or Live off, while it is sent again: it is not written; what fails after Live is off is not kept', async () => {
  const { live, s, did, say } = setup()
  for (const letGo of [() => live.dismiss(), () => live.off()]) {
    s.answer = limited()
    await say([1, 2])
    let answer = (_: string) => {}
    s.answer = new Promise<string>((r) => (answer = r))
    const landed = live.retry()
    expect(live.failure).toMatchObject({ retrying: true })
    letGo()
    answer('too late')
    await landed
    expect(live.failure).toBeNull()
  }
  s.answer = limited()
  const last = say([1, 2])
  live.off()
  await last
  expect(live.failure).toBeNull()
  expect(did).toEqual([])
})
