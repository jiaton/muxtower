import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  forgetVoiceElement,
  heardSummary,
  pieces,
  readAll,
  sayFound,
  setCallPlayer,
  setLiveListening,
  setVoiceSource,
  speak,
  speakable,
  stopSpeaking,
  useSpeech,
} from './speech'

// What the hub's voice was asked to say; it plays over Live's call path here, each piece done at once.
const said: string[] = []
const say = async (text: string) => (said.push(text), new Blob(['mp3']))
beforeEach(() => {
  said.length = 0
  setVoiceSource(async () => ({ say }))
  setCallPlayer(() => ({ play: async () => {}, stop: () => {} }))
  setLiveListening(() => true)
  useSpeech.setState({ readAloud: true, speaking: false, last: null, unheard: {}, front: null })
})
afterEach(() => {
  stopSpeaking()
  setVoiceSource(null)
  setCallPlayer(null)
  setLiveListening(() => false)
  vi.unstubAllGlobals()
})

it('says a long text in pieces, at sentence ends where it can', () => {
  const text = '第一句话说完了。'.repeat(30)
  const parts = pieces(text, 60)
  expect(parts.every((p) => p.length <= 60)).toBe(true)
  expect(parts.every((p) => p.endsWith('。'))).toBe(true)
  expect(parts.join('')).toBe(text)
})

it('reads a reply whole without its code or markdown marks', () => {
  expect(speakable('**Done.** Run `make check`:\n```sh\nmake check\n```\nSee [docs](http://x).')).toBe(
    'Done. Run make check: a block of code. See docs.',
  )
})

it('says a summary of the session in front only; one that came while away is marked new, not said later', async () => {
  const inFront = () => 'd/s1'
  await heardSummary({ key: 'd/other', text: '别的会话做完了', reply: 'r' }, 'd', inFront)
  expect(said).toEqual([]) // not the one in front: not said
  expect(useSpeech.getState().unheard).toEqual({ 'd/other': true }) // Play shows it new
  await heardSummary({ key: 'd/s1', text: '测试修好了，等你确认', reply: 'Fixed it.\n```\ncode\n```' }, 'd', inFront)
  expect(said).toEqual(['测试修好了，等你确认'])
  Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
  await heardSummary({ key: 'd/s1', text: '又一轮', reply: 'r' }, 'd', inFront)
  Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
  expect(said).toHaveLength(1) // the page hidden: not said
  expect(useSpeech.getState().unheard['d/s1']).toBe(true)
  await sayFound('d/s1', { text: '又一轮', reply: 'r' }, { trigger: 'play', daemonId: 'd' }) // played
  expect(said.at(-1)).toBe('又一轮')
  expect(useSpeech.getState().unheard['d/s1']).toBeUndefined()
  useSpeech.setState({ front: { key: 'd/s1', reply: 'Fixed it.\n```\ncode\n```' } })
  expect(readAll('read-all')).toBe(true) // the latest reply of the session in front
  await vi.waitFor(() => expect(said.at(-1)).toBe('Fixed it. a block of code.'))
})

it('a summary that could not be made says why, then the start of the reply', async () => {
  await heardSummary({ key: 'd/s1', text: null, reply: 'The build is green.', error: 'failed', language: 'en' }, 'd', () => 'd/s1')
  expect(said).toEqual(['The summary could not be made. The build is green.'])
  stopSpeaking()
  expect(useSpeech.getState().speaking).toBe(false)
})

it('is quiet while it speaks and for a tail after, and knows what overlapped that time', async () => {
  const { quiet, overlapsSpeech, speak, TAIL_MS } = await import('./speech')
  vi.useFakeTimers()
  vi.setSystemTime(10_000)
  let finish: (() => void) | undefined
  setCallPlayer(() => ({ play: () => new Promise<void>((done) => (finish = done)), stop: () => {} }))
  await speak('一句话', { trigger: 'play' })
  expect(quiet()).toBe(true)
  vi.setSystemTime(12_000)
  finish?.() // done speaking at 12000
  for (let i = 0; i < 10; i++) await Promise.resolve()
  expect(useSpeech.getState().speaking).toBe(false)
  expect(quiet()).toBe(true) // the tail
  expect(overlapsSpeech(11_500, 13_000)).toBe(true) // began while it spoke, ended after
  vi.setSystemTime(12_000 + TAIL_MS + 1)
  expect(quiet()).toBe(false)
  expect(overlapsSpeech(12_000 + TAIL_MS + 1, 14_000)).toBe(false)
  vi.useRealTimers()
})

describe("the hub's voice in Live", () => {
  const audios: string[] = []
  beforeEach(() => {
    audios.length = 0
    forgetVoiceElement()
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:mp3', revokeObjectURL: () => {} }))
    vi.stubGlobal(
      'Audio',
      class {
        src = ''
        onended: (() => void) | null = null
        paused = true
        constructor() {
          audios.push('made')
        }
        play() {
          this.paused = false
          setTimeout(() => this.onended?.(), 0)
          return Promise.resolve()
        }
        pause() {
          this.paused = true
        }
      },
    )
  })

  it("plays through Live's call path while it is open: no media element; stopping stops it", async () => {
    const played: Blob[] = []
    const player = { play: vi.fn(async (b: Blob) => void played.push(b)), stop: vi.fn() }
    setCallPlayer(() => player)
    await speak('Done. Both tests pass.', { trigger: 'play' })
    await vi.waitFor(() => expect(useSpeech.getState().speaking).toBe(false))
    expect(played).toHaveLength(1)
    expect(audios).toEqual([]) // never an <audio> element: nothing played as media
    stopSpeaking()
    expect(player.stop).toHaveBeenCalled()
  })

  it('plays as media through its <audio> element when the call path is not open (outside Live, or turned off)', async () => {
    setCallPlayer(() => null)
    await speak('Done. Both tests pass.', { trigger: 'play' })
    await vi.waitFor(() => expect(useSpeech.getState().speaking).toBe(false))
    expect(audios).toEqual(['made'])
  })
})
