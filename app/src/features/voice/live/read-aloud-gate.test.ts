import { onlineManager, QueryClientProvider } from '@tanstack/react-query'
import { renderHook } from '@testing-library/react'
import { createElement } from 'react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { spokenListeners } from '@/lib/api/streams'
import { queryClient } from '@/lib/query'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useNoVoice } from '../api/use-no-voice'
import { setLiveTarget, stopLive, useLive, type Phase } from './engine'
import { holdMedia, runMediaAction } from './media'
import { resetMediaLog } from './media-log'
import { LivePipeline } from './pipeline'
import { play, playSession } from './play'
import { forgetVoiceElement, readAll, stopSpeaking, useSpeech } from './speech'

/**
 * What may make this page speak, one test per way it once did when it should not: only what is asked for,
 * or a turn's summary while Live listens, and only in the hub's voice. Everything goes in where it does for
 * real (a stream frame, a media key, a press) and is heard at the two ends sound can leave by.
 */

const browserVoice: string[] = [] // said in the browser's own voice: never
let played = 0 // pieces of the hub's voice
let finish: (() => void) | null = null
let logged: Record<string, unknown>[] = []
let id = ''

beforeEach(() => {
  browserVoice.length = 0
  played = 0
  finish = null
  logged = []
  queryClient.clear()
  forgetVoiceElement()
  vi.stubGlobal('SpeechSynthesisUtterance', function (this: { text: string }, text: string) {
    this.text = text
  })
  vi.stubGlobal('speechSynthesis', {
    getVoices: () => [],
    cancel: vi.fn(),
    speak: (u: { text: string; onend?: () => void }) => (browserVoice.push(u.text), u.onend?.()),
  })
  vi.stubGlobal(
    'Audio',
    class {
      loop = false
      paused = true
      onended: (() => void) | null = null
      addEventListener() {}
      removeAttribute() {}
      play() {
        if (this.loop) return Promise.resolve()
        played += 1
        finish = () => this.onended?.()
        return Promise.resolve()
      }
      pause() {}
    },
  )
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:voice', revokeObjectURL: () => undefined }))
  server.use(
    http.post(`${DAEMON_URL}/v1/diagnostics`, async ({ request }) => {
      logged.push(...((await request.json()) as { entries: Record<string, unknown>[] }).entries)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  id = addDaemon().id
  setLiveTarget({ daemonId: id, sessionId: 's1' })
  useSpeech.setState({
    readAloud: true,
    speaking: false,
    last: null,
    unheard: {},
    front: { key: `${id}/s1`, daemonId: id, sessionId: 's1', name: 'web-app', reply: 'A made-up reply.' },
  })
})
afterEach(() => {
  stopSpeaking()
  useLive.setState({ phase: 'off' })
  useSpeech.setState({ readAloud: false, front: null, caption: null })
  setLiveTarget(null)
  holdMedia(null)
  resetMediaLog()
  onlineManager.setOnline(true)
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

const voice = (status: object, say: () => Response | Promise<Response> = mp3) =>
  server.use(
    http.get(`${DAEMON_URL}/v1/tts`, () => HttpResponse.json(status)),
    http.post(`${DAEMON_URL}/v1/tts`, () => say()),
  )
const mp3 = () => new HttpResponse(new Blob(['mp3']), { headers: { 'Content-Type': 'audio/mpeg' } })
const VOICE = { available: true, why_not: null }
const NONE = { available: false, why_not: 'off' }
const summary = (text = 'A made-up summary.') => {
  for (const heard of spokenListeners) heard(id, { type: 'spoken', session_id: 's1', text, reply: 'r', language: 'en' })
}
const why = () => (useSpeech.getState() as { trouble?: { why: string } | null }).trouble?.why
const isNew = () => Boolean(useSpeech.getState().unheard[`${id}/s1`])
/** Long enough for anything on its way to have been said. */
const quiet = () => new Promise((r) => setTimeout(r, 80))
const live = (phase: Phase) => useLive.setState({ phase })

it('1. a summary with no voice on the hub: nothing is said, the page says why, and it is new', async () => {
  voice(NONE)
  live('listening')
  summary()
  await quiet()
  expect(browserVoice).toEqual([])
  expect(why()).toBe('off')
  expect(isNew()).toBe(true)
})

it.each(['paused', 'off', 'error', 'starting'] as const)('2, 3. a summary with Live %s is not said, but new', async (phase) => {
  voice(VOICE)
  live(phase)
  summary()
  await quiet()
  expect([browserVoice, played]).toEqual([[], 0])
  expect(isNew()).toBe(true)
})

it('3. a summary that lands while Live is being turned off, or whose sound comes once it is paused, is not said', async () => {
  voice(VOICE)
  live('listening')
  const off = stopLive() // the microphone and its models still going
  summary()
  await off
  await quiet()
  expect([browserVoice, played]).toEqual([[], 0])

  let sound = () => {}
  voice(VOICE, () => new Promise((r) => (sound = () => r(mp3()))))
  live('listening')
  summary()
  await vi.waitFor(() => expect(useSpeech.getState().speaking).toBe(true))
  live('paused')
  sound()
  await quiet()
  expect([browserVoice, played]).toEqual([[], 0])
})

it('4. the voice asked about once in vain is asked about again, not taken for none', async () => {
  server.use(http.get(`${DAEMON_URL}/v1/tts`, () => HttpResponse.error()))
  live('listening')
  summary()
  await quiet()
  expect(browserVoice).toEqual([])
  expect(why()).toBe('unreachable')
  voice(VOICE)
  summary()
  await vi.waitFor(() => expect(played).toBe(1))
  expect(browserVoice).toEqual([])
  expect(why()).toBeUndefined()
})

it('5. a summary that comes before the hub has said it has a voice waits for that, and is said in it', async () => {
  server.use(
    http.get(`${DAEMON_URL}/v1/tts`, async () => {
      await new Promise((r) => setTimeout(r, 40))
      return HttpResponse.json(VOICE)
    }),
    http.post(`${DAEMON_URL}/v1/tts`, mp3),
  )
  live('listening')
  summary()
  await vi.waitFor(() => expect(played).toBe(1))
  expect(browserVoice).toEqual([])
})

it('6. the voice failing midway stops there and says why: the rest is said by no other voice', async () => {
  let asked = 0
  voice(VOICE, () => (++asked === 1 ? mp3() : HttpResponse.json({ detail: 'cap' }, { status: 503 })))
  live('listening')
  summary('One made-up sentence. '.repeat(20))
  await vi.waitFor(() => expect(played).toBe(1))
  finish!()
  await vi.waitFor(() => expect(useSpeech.getState().speaking).toBe(false))
  await quiet()
  expect([browserVoice, played]).toEqual([[], 1])
  expect(why()).toBe('cap')
})

it.each(['play', 'pause', 'nexttrack', 'previoustrack'] as const)('7. the media key %s says nothing while Live is paused', async (key) => {
  voice(VOICE)
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, () => HttpResponse.json({ text: 'A summary.', reply: 'r', language: 'en' })))
  Object.defineProperty(navigator, 'mediaSession', { value: { setActionHandler() {} }, configurable: true })
  live('listening')
  await quiet() // the controls held
  live('paused')
  runMediaAction(key, 'test')
  await quiet()
  expect([browserVoice, played]).toEqual([[], 0])
})

it('8. Read all with no voice says nothing, and why', async () => {
  voice(NONE)
  expect(readAll('read-all')).toBe(true)
  await quiet()
  expect(browserVoice).toEqual([])
  expect(why()).toBe('off')
})

it.each(['repeat', 'read'] as const)('9. "%s" thought heard while Live is paused does nothing: only "resume" is', async (command) => {
  const speech = vi.fn(() => true)
  const heard = vi.fn()
  const pipeline = new LivePipeline({
    transcribe: () => Promise.reject(new Error('not asked')),
    ops: () => ({ append: () => {}, clear: () => {}, undo: () => false, send: () => 'empty' }),
    cue: () => {},
    speech,
    heard,
  })
  pipeline.pause()
  await pipeline.spotted(command, { daemonId: id, sessionId: 's1' })
  expect(speech).not.toHaveBeenCalled()
  expect(heard).toHaveBeenLastCalledWith({ kind: 'ignored', why: 'paused' })
  await pipeline.spotted('resume', { daemonId: id, sessionId: 's1' })
  expect(pipeline.state).toBe('listening')
})

it('10. Play in the header with no voice says nothing and why, and no summary is made for it', async () => {
  voice(NONE)
  let made = 0
  server.use(
    http.post(
      `${DAEMON_URL}/v1/sessions/s1/spoken`,
      () => ((made += 1), HttpResponse.json({ text: 'A summary.', reply: 'r', language: 'en' })),
    ),
  )
  expect(await playSession({ daemonId: id, sessionId: 's1', name: 'web-app', reply: 'A made-up reply.' })).toBe(false)
  await quiet()
  expect([browserVoice, made]).toEqual([[], 0])
  expect(why()).toBe('off')
})

it("11. why something cannot be read is said in the hub's voice too, or not at all", async () => {
  voice(NONE)
  useSpeech.setState({ front: { key: `${id}/s1`, daemonId: id, sessionId: 's1', name: 'web-app', reply: null } })
  holdMedia({ title: 'held' })
  Object.defineProperty(navigator, 'mediaSession', { value: { setActionHandler() {} }, configurable: true })
  runMediaAction('nexttrack', 'test') // "Nothing to read yet"
  await quiet()
  expect(browserVoice).toEqual([])
  expect(why()).toBe('off')
})

it('pausing Live stops a summary being said, not a reply that was asked for', async () => {
  voice(VOICE)
  live('listening')
  summary()
  await vi.waitFor(() => expect(played).toBe(1))
  live('paused')
  expect(useSpeech.getState().speaking).toBe(false)
  live('listening')
  readAll('read-all')
  await vi.waitFor(() => expect(played).toBe(2))
  live('paused')
  expect(useSpeech.getState().speaking).toBe(true)
})

it('the log says what asked for speech and what came of it, with Live off too, and never the words', async () => {
  voice(NONE)
  readAll('read-all')
  await vi.waitFor(() =>
    expect(logged.find((e) => e.e === 'speech')).toMatchObject({ trigger: 'read-all', outcome: 'blocked', why: 'off' }),
  )
  logged = []
  voice(VOICE)
  live('listening')
  summary()
  await vi.waitFor(() => expect(played).toBe(1))
  live('off')
  await vi.waitFor(() => expect(logged.find((e) => e.e === 'speech')).toMatchObject({ trigger: 'summary', outcome: 'playing' }))
  expect(JSON.stringify(logged)).not.toMatch(/made-up|web-app/i)
})

it("10. Play works with Live off, in the hub's voice", async () => {
  voice(VOICE)
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, () => HttpResponse.json({ text: 'A summary.', reply: 'r', language: 'en' })))
  await playSession({ daemonId: id, sessionId: 's1', name: 'web-app', reply: 'Another made-up reply.' })
  await vi.waitFor(() => expect(played).toBe(1))
  expect(browserVoice).toEqual([])
})

/** Play's summary, made on the hub only once `made()` is called. */
const slowSummary = () => {
  let made = () => {}
  const asked = vi.fn()
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, async () => {
      asked()
      await new Promise<void>((r) => (made = r))
      return HttpResponse.json({ text: 'A summary.', reply: 'r', language: 'en' })
    }),
  )
  return { asked, made: () => made() }
}
const target = () => ({ daemonId: id, sessionId: 's1' })
const ASKS = {
  "Live's Play": () => play(target(), { trigger: 'play' }),
  'the spoken "repeat"': () => play(target(), { trigger: 'voice-command' }),
  "the header's Play": () => playSession({ ...target(), name: 'web-app', reply: 'One more made-up reply.' }),
  "a media button's Play": async () => runMediaAction('previoustrack', 'test'),
}
const STOPS = {
  'Live turned off': () => stopLive(),
  'Read aloud turned off': () => useSpeech.getState().setReadAloud(false),
  Stop: () => stopSpeaking(),
}

it.each(Object.keys(ASKS).flatMap((ask) => Object.keys(STOPS).map((stop) => [ask, stop] as const)))(
  'asked for by %s, then %s while its summary is made: it is not said',
  async (ask, stop) => {
    voice(VOICE)
    Object.defineProperty(navigator, 'mediaSession', { value: { setActionHandler() {} }, configurable: true })
    const summaryOf = slowSummary()
    live('listening')
    await quiet() // the controls held
    void ASKS[ask as keyof typeof ASKS]()
    await vi.waitFor(() => expect(summaryOf.asked).toHaveBeenCalled())
    await STOPS[stop as keyof typeof STOPS]()
    expect(useSpeech.getState().asking).toBeNull() // Play is a button to press again, not still asking
    summaryOf.made()
    await quiet()
    expect([browserVoice, played]).toEqual([[], 0])
  },
)

it('pausing Live does not stop a Play whose summary is still being made', async () => {
  voice(VOICE)
  const summaryOf = slowSummary()
  live('listening')
  void ASKS["Live's Play"]()
  await vi.waitFor(() => expect(summaryOf.asked).toHaveBeenCalled())
  live('paused')
  summaryOf.made()
  await vi.waitFor(() => expect(played).toBe(1))
})

it('a summary being said, then cut off by the Play that was waiting: the wait is not ended by it', async () => {
  voice(VOICE)
  const summaryOf = slowSummary()
  live('listening')
  void ASKS["Live's Play"]()
  await vi.waitFor(() => expect(summaryOf.asked).toHaveBeenCalled())
  summary('The first of two. ')
  await vi.waitFor(() => expect(played).toBe(1))
  summary('The second of two. ')
  await vi.waitFor(() => expect(played).toBe(2))
  summaryOf.made()
  await vi.waitFor(() => expect(played).toBe(3))
})

it('offline, Play says why at once, and nothing speaks by itself once back online', async () => {
  onlineManager.setOnline(false)
  server.use(http.get(`${DAEMON_URL}/v1/tts`, () => HttpResponse.error()))
  expect(await play(target(), { trigger: 'play' })).toBe(false)
  expect(why()).toBe('unreachable')
  voice(VOICE)
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, () => HttpResponse.json({ text: 'A summary.', reply: 'r', language: 'en' })))
  onlineManager.setOnline(true)
  await quiet()
  expect([browserVoice, played]).toEqual([[], 0])
  await play(target(), { trigger: 'play' }) // asked for again: said
  await vi.waitFor(() => expect(played).toBe(1))
})

it('a check of the voice held up for whatever reason is given up after three seconds', async () => {
  const held = vi.spyOn(queryClient, 'fetchQuery').mockReturnValue(new Promise(() => {}))
  vi.useFakeTimers()
  const asked = play(target(), { trigger: 'play' })
  await vi.advanceTimersByTimeAsync(3000)
  expect(await asked).toBe(false)
  expect(why()).toBe('unreachable')
  held.mockRestore()
})

it('refused by the voice, then well again: the page finds out by itself, within about a minute', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  voice({ available: false, why_not: 'quota' })
  let asked = 0
  server.events.on('request:start', ({ request }) => void (request.method === 'GET' && request.url.endsWith('/v1/tts') && asked++))
  const { result, unmount } = renderHook(() => useNoVoice(id), {
    wrapper: ({ children }) => createElement(QueryClientProvider, { client: queryClient }, children),
  })
  await vi.waitFor(() => expect(result.current).toBe('quota'))
  voice(VOICE)
  await vi.advanceTimersByTimeAsync(61_000)
  await vi.waitFor(() => expect(result.current).toBeNull())
  const now = asked
  await vi.advanceTimersByTimeAsync(180_000)
  expect(asked).toBe(now) // a voice that is there is not asked about over and over
  unmount()
  server.events.removeAllListeners()
})

it('a summary never cuts off what was asked for, sounding or about to: it is new instead', async () => {
  voice(VOICE)
  live('listening')
  readAll('read-all')
  summary() // before its first sound
  await vi.waitFor(() => expect(played).toBe(1))
  summary()
  await quiet()
  expect(useSpeech.getState().caption).toMatchObject({ kind: 'reply', done: false })
  expect(played).toBe(1)
  expect(isNew()).toBe(true)
  finish!()
  await vi.waitFor(() => expect(useSpeech.getState().speaking).toBe(false))
  summary()
  await vi.waitFor(() => expect(played).toBe(2)) // nothing asked for any more: said
})

it.each(['off', 'key', 'cap', 'quota'])(
  'the media controls are let go while the hub has no voice (%s), and held again once it has',
  async (reason) => {
    Object.defineProperty(navigator, 'mediaSession', { value: { setActionHandler() {} }, configurable: true })
    const status = (s: object) => queryClient.setQueryData(['daemon', id, 'tts'], s)
    const metadata = () => (navigator.mediaSession as { metadata?: unknown }).metadata ?? null
    vi.stubGlobal('MediaMetadata', class {})
    status(VOICE)
    live('listening')
    await vi.waitFor(() => expect(metadata()).not.toBeNull())
    status({ available: false, why_not: reason })
    expect(metadata()).toBeNull()
    status(VOICE)
    await vi.waitFor(() => expect(metadata()).not.toBeNull())
  },
)

it('one failed check of the voice does not let the media controls go', async () => {
  Object.defineProperty(navigator, 'mediaSession', { value: { setActionHandler() {} }, configurable: true })
  vi.stubGlobal('MediaMetadata', class {})
  const metadata = () => (navigator.mediaSession as { metadata?: unknown }).metadata ?? null
  live('listening')
  await vi.waitFor(() => expect(metadata()).not.toBeNull())
  server.use(http.get(`${DAEMON_URL}/v1/tts`, () => HttpResponse.error()))
  summary()
  await vi.waitFor(() => expect(why()).toBe('unreachable'))
  expect(metadata()).not.toBeNull()
})
