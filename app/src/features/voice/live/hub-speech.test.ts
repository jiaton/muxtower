import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { VoiceError, type HubVoice } from './hub-voice'
import { forgetVoiceElement, setVoiceSource, speak, stopSpeaking, useSpeech } from './speech'

const played: string[] = []
let finishAudio: (() => void) | null = null

beforeEach(() => {
  played.length = 0
  vi.stubGlobal(
    'URL',
    Object.assign(URL, { createObjectURL: (b: Blob & { label?: string }) => `blob:${b.label}`, revokeObjectURL: () => {} }),
  )
  vi.stubGlobal(
    'Audio',
    class {
      onended: (() => void) | null = null
      onerror: (() => void) | null = null
      paused = false
      src: string
      constructor(src: string) {
        this.src = src
      }
      play() {
        played.push(this.src)
        finishAudio = () => this.onended?.()
        return Promise.resolve()
      }
      pause() {
        this.paused = true
      }
    },
  )
  useSpeech.setState({ speaking: false, trouble: null })
})
afterEach(() => {
  setVoiceSource(null)
  vi.unstubAllGlobals()
})

const blob = (label: string) => Object.assign(new Blob(['mp3']), { label })
const useVoice = (say: HubVoice) => setVoiceSource(async () => ({ say }))
const settle = () => new Promise((r) => setTimeout(r, 0))

it("speaks in the hub's voice, the next piece fetched while one plays", async () => {
  const asked: string[] = []
  useVoice(async (text) => (asked.push(text), blob(text.slice(0, 4))))
  await speak('第一句话。'.repeat(40) + '最后一句。', { trigger: 'play' }) // more than one piece
  await settle()
  expect(played).toHaveLength(1)
  expect(asked).toHaveLength(2) // the second asked before the first finished
  expect(useSpeech.getState().speaking).toBe(true)
  while (useSpeech.getState().speaking) {
    finishAudio?.()
    await settle()
  }
  expect(played.length).toBe(asked.length)
})

it('says nothing when the hub makes no audio, and keeps why until something is said', async () => {
  useVoice(() => Promise.reject(new VoiceError('quota')))
  expect(await speak('部署好了。', { trigger: 'play', daemonId: 'd' })).toBe(false)
  expect(played).toEqual([])
  expect(useSpeech.getState().trouble).toEqual({ why: 'quota', daemonId: 'd' })
  expect(useSpeech.getState().caption).toBeNull()
  useVoice(async (text) => blob(text))
  expect(await speak('部署好了。', { trigger: 'play', daemonId: 'd' })).toBe(true)
  expect(useSpeech.getState().trouble).toBeNull()
  stopSpeaking()
  expect(useSpeech.getState().speaking).toBe(false)
})

it('stop cuts it off', async () => {
  useVoice(async (text) => blob(text))
  await speak('一句话', { trigger: 'play' })
  await settle()
  stopSpeaking()
  expect(useSpeech.getState().speaking).toBe(false)
  finishAudio?.()
  await settle()
  expect(played).toHaveLength(1) // nothing more after stop
})

it('a sound the browser refuses to play stops there, and says so', async () => {
  useVoice(async (text) => blob(text))
  vi.stubGlobal(
    'Audio',
    class {
      play = () => Promise.reject(new DOMException('needs a gesture', 'NotAllowedError'))
      pause() {}
    },
  )
  forgetVoiceElement()
  await speak('一句话', { trigger: 'summary' })
  await settle()
  expect(useSpeech.getState()).toMatchObject({ speaking: false, trouble: { why: 'unplayed' } })
  forgetVoiceElement()
})
