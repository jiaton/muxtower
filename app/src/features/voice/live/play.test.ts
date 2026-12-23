import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { addDaemon } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { play } from './play'
import { setCallPlayer, setVoiceSource, stopSpeaking, useSpeech } from './speech'

const said: string[] = []
beforeEach(() => {
  said.length = 0
  setVoiceSource(async () => ({ say: async (text) => (said.push(text), new Blob(['mp3'])) }))
  setCallPlayer(() => ({ play: async () => {}, stop: () => {} }))
  useSpeech.setState({ unheard: {}, last: null })
})
afterEach(() => {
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
