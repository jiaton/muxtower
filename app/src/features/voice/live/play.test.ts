import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { play, playSession, SUMMARY_MS } from './play'
import { setCallPlayer, setVoiceSource, stopSpeaking, useSpeech } from './speech'

const said: string[] = []
beforeEach(() => {
  said.length = 0
  setVoiceSource(async () => ({ say: async (text) => (said.push(text), new Blob(['mp3'])) }))
  setCallPlayer(() => ({ play: async () => {}, stop: () => {} }))
  useSpeech.setState({ unheard: {}, last: null })
})
afterEach(() => {
  vi.restoreAllMocks() // the summary's time limit, spied on by some
  stopSpeaking()
  setVoiceSource(null)
  setCallPlayer(null)
})

it("asks the hub for the latest reply's summary (kept, or made now) and says it, clearing new", async () => {
  let asked = 0
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, () => {
      asked += 1
      return HttpResponse.json({ at: '2026-11-17T10:00:00Z', text: '部署好了', reply: 'Deployed.', reply_hash: 'h' })
    }),
  )
  const daemon = addDaemon()
  useSpeech.setState({ unheard: { [`${daemon.id}/s1`]: true } })
  expect(await play({ daemonId: daemon.id, sessionId: 's1' }, { trigger: 'play' })).toBe(true)
  expect(asked).toBe(1)
  expect(said).toEqual(['部署好了'])
  expect(useSpeech.getState().unheard).toEqual({})
})

it('says why when it cannot', async () => {
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, () => HttpResponse.json({ detail: 'limit' }, { status: 409 })))
  useSpeech.setState({ front: { key: 'x', reply: '测试修好了。' } }) // said in the language of what is there
  const daemon = addDaemon()
  expect(await play({ daemonId: daemon.id, sessionId: 's1' }, { trigger: 'play' })).toBe(false)
  expect(said[0]).toBe('今天的语音总结已到上限')
})

it('says the same in English when that is what is there', async () => {
  server.use(http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, () => HttpResponse.json({ detail: 'unavailable' }, { status: 409 })))
  useSpeech.setState({ front: { key: 'x', reply: 'Fixed the test.' } })
  const daemon = addDaemon()
  expect(await play({ daemonId: daemon.id, sessionId: 's1' }, { trigger: 'play' })).toBe(false)
  expect(said[0]).toBe('No summarizer is set up')
})

/** The summary request's own time limit, fired by the test: `AbortSignal.timeout` as Play calls it. */
function timeLimit() {
  let limit = new AbortController()
  const timeout = vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => limit.signal)
  const fire = () => {
    limit.abort(new DOMException('signal timed out', 'TimeoutError'))
    limit = new AbortController() // the next request gets a limit of its own
  }
  return { timeout, fire }
}

it('gives up on a summary request no answer comes to, says it failed, and says nothing when it comes late', async () => {
  const { timeout, fire } = timeLimit()
  let answer!: () => void
  const late = new Promise<void>((resolve) => (answer = resolve))
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, async () => {
      await late // the link stalled
      return HttpResponse.json({ at: '2026-11-17T10:00:00Z', text: 'Too late.', reply: 'Deployed.', reply_hash: 'h' })
    }),
  )
  const daemon = addDaemon()
  const playing = playSession({ daemonId: daemon.id, sessionId: 's1', name: 'web-app', reply: 'Deployed.' })
  await vi.waitFor(() => expect(timeout).toHaveBeenCalledWith(SUMMARY_MS))
  expect(useSpeech.getState().asking).toBe(`${daemon.id}/s1`)
  fire()
  expect(await playing).toBe(false)
  expect(useSpeech.getState().asking).toBeNull()
  expect(said).toEqual(['The summary could not be made']) // the usual words for a failure
  answer()
  await new Promise((r) => setTimeout(r, 20))
  expect(said).toEqual(['The summary could not be made'])
})

it('says the summary the hub kept on the next Play after one that gave up', async () => {
  const { timeout, fire } = timeLimit()
  let stalled = true
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/spoken`, async () => {
      if (stalled) await new Promise(() => {}) // no answer: the hub goes on making it, and keeps it
      return HttpResponse.json({ at: '2026-11-17T10:00:00Z', text: 'Deployed it.', reply: 'Deployed.', reply_hash: 'h' })
    }),
  )
  const daemon = addDaemon()
  const session = { daemonId: daemon.id, sessionId: 's1', name: 'web-app', reply: 'Deployed.' }
  const first = playSession(session)
  await vi.waitFor(() => expect(timeout).toHaveBeenCalled())
  fire()
  expect(await first).toBe(false)
  stalled = false
  said.length = 0
  expect(await playSession(session)).toBe(true)
  expect(said).toEqual(['Deployed it.'])
})
