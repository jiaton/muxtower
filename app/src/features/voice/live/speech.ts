import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { mergeWithDefaults } from '@/lib/persist-merge'
import { hubVoiceFor, VoiceError, type FoundVoice, type NoVoice } from './hub-voice'
import { afterOwnAudio, showSaying } from './media'
import { errorFields, logMedia, logSpeech } from './media-log'
import { languageOf, spokenIn } from './packs'

/**
 * Live's Read aloud: a listened session's turns said in a few words when they end (the daemon's spoken
 * summaries, `listen/`), its full reply on asking, in the hub's voice, in the language
 * of what is said (its own words, such as "a block of code", from its language's pack). Never in the browser's
 * own voice: with no voice on the hub nothing is said, and the page says why (`trouble`, `VoiceGuide`).
 * Everything said goes through `speak`, which is told what asked for it (`Trigger`). Long text goes in pieces. While it speaks, Live writes nothing:
 * it hears nothing at all, nor for a moment after (`TAIL_MS`), and drops anything it heard that overlapped
 * that time (`pipeline.ts`, `engine.ts`): "stop" is the button then; the spoken commands work once it is done.
 */

const PIECE = 180 // characters asked of the hub's voice at once, at most
/** After speaking, how long Live still hears nothing: the last of it echoing in the room or the car. */
export const TAIL_MS = 600

// When it spoke (ms since the epoch): each window from its start to its end plus the tail; the one still
// speaking ends at Infinity. Live hears nothing in them, and drops what it heard overlapping them.
const windows: { from: number; to: number }[] = []
const now = () => Date.now()

/** Whether Live must hear nothing now: speaking, or just done (the tail). */
export function quiet(at = now()): boolean {
  return windows.some((w) => at >= w.from && at < w.to)
}

/** Whether what was heard from `from` to `to` overlapped speaking (or its tail), even partly. */
export function overlapsSpeech(from: number, to: number): boolean {
  return windows.some((w) => from < w.to && to > w.from)
}

function began() {
  const last = windows.at(-1)
  if (!last || last.to !== Infinity) windows.push({ from: now(), to: Infinity })
  if (windows.length > 20) windows.shift()
}

function ended() {
  const last = windows.at(-1)
  if (last && last.to === Infinity) last.to = now() + TAIL_MS
}
const CODE = /```[\s\S]*?```/g

export interface Said {
  /** Whose: the session (`entryKey`) it is about. */
  key: string
  text: string | null
  reply: string | null
  /** What it is in (a tag: zh, en, …): the voice and Read aloud's own words. */
  language?: string
}

/** Why nothing could be said, as the hub says it (`listen/service.py` Problem). */
export type Problem = 'unavailable' | 'limit' | 'failed'

export interface Front {
  key: string
  daemonId?: string
  sessionId?: string
  name?: string
  reply: string | null
}

export interface Caption {
  /** Whose: the session's name. */
  title: string
  kind: 'summary' | 'reply'
  pieces: string[]
  /** The piece being said. */
  at: number
  done: boolean
}

/** The hub's voice missing or failing, and whose hub. */
export interface Trouble {
  why: NoVoice
  daemonId: string | null
}

/** What asked for speech: a turn that ended (unasked), or the owner, by a button, a media key or a command. */
export type Trigger = 'summary' | 'play' | 'read-all' | 'media-key' | 'voice-command'

/** Why a summary that came is not said (it is marked new instead). */
type Unwanted = 'live not listening' | 'read aloud off' | 'not in front' | 'page hidden' | 'saying what was asked for'

const CAPTION_MS = 4000 // the caption stays this long after the speaking ends (unless kept)

interface SpeechState {
  readAloud: boolean
  setReadAloud: (on: boolean) => void
  speaking: boolean
  last: Said | null
  /** Sessions (`entryKey`) with a summary that came while away (page hidden, another session in front):
   *  not said unasked later; Play shows it is new. */
  unheard: Record<string, true>
  /** The session in front: its key and ids, its name, and its latest reply (Live's bar says), for Play,
   *  Read all, the caption and the phone's media controls. */
  front: Front | null
  /** What is being said, shown as it is said (`ReadAloudCaption`): until a few seconds after, or kept. */
  caption: Caption | null
  /** The caption kept open (tapped). */
  captionKept: boolean
  /** The session (`entryKey`) whose summary Play is asking for, until it comes (or fails). */
  asking: string | null
  /** Why the last thing asked for was not said, or not to its end (`VoiceGuide`), until put away. */
  trouble: Trouble | null
}

export const useSpeech = create<SpeechState>()(
  persist(
    (set) => ({
      readAloud: false,
      setReadAloud: (readAloud) => {
        if (!readAloud) stopSpeaking()
        set({ readAloud })
      },
      speaking: false,
      last: null,
      unheard: {},
      front: null,
      trouble: null,
      asking: null,
      caption: null,
      captionKept: false,
    }),
    { name: 'muxtower.read-aloud', version: 1, merge: mergeWithDefaults, partialize: (s) => ({ readAloud: s.readAloud }) },
  ),
)

/** What is said of a reply read whole: no code read out (named, in its language), nor markdown's marks. */
export function speakable(reply: string, language = languageOf(reply)): string {
  return reply
    .replace(CODE, ` ${spokenIn(language).code}. `)
    .replace(/`([^`]*)`/g, '$1')
    .replace(/[#*_>|]+/g, ' ')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
}

/** Text in pieces, each asked of the hub on its own: at the end of a sentence where it can, else at a comma, else cut. */
export function pieces(text: string, size = PIECE): string[] {
  const out: string[] = []
  let rest = text.trim()
  while (rest.length > size) {
    const window = rest.slice(0, size)
    const at = Math.max(...['。', '！', '？', '. ', '! ', '? ', '\n'].map((m) => window.lastIndexOf(m)))
    const comma = Math.max(...['，', '；', ', ', '; '].map((m) => window.lastIndexOf(m)))
    const cut = at > size / 3 ? at + 1 : comma > size / 3 ? comma + 1 : size
    out.push(rest.slice(0, cut).trim())
    rest = rest.slice(cut).trim()
  }
  if (rest) out.push(rest)
  return out
}

let run = 0 // each new speech: the ones before it stop
let saying: Trigger | null = null // what asked for the speech under way, from its asking for a voice to its end

let asks = 0 // each thing asked for whose words are still to come (a summary being made), and each Stop
/** Something is asked for whose words come later (Play): what it returns is false once anything stopped speech
 *  (a Stop, Live or Read aloud turned off) or something else was asked for since, and then it is not said. */
export function newAsk(): () => boolean {
  const mine = ++asks
  return () => mine === asks
}

/** Where the voice comes from: the hub (`hub-voice.ts`). Tests give their own. */
let voiceFor: (daemonId: string | null) => Promise<FoundVoice> = hubVoiceFor
export function setVoiceSource(source: ((daemonId: string | null) => Promise<FoundVoice>) | null) {
  voiceFor = source ?? hubVoiceFor
}
/** The voice of a daemon's hub, or why there is none. */
export const findVoice = (daemonId: string | null) => voiceFor(daemonId)

/** Whether Live is on and writing (not paused, starting or going off): `engine.ts`, which owns it, says. */
let liveListening = () => false
export function setLiveListening(listening: () => boolean) {
  liveListening = listening
}

let playing: HTMLAudioElement | null = null

/** Where the hub's voice plays while Live's call path is open (`call-audio.ts`): WebRTC audio, the phone
 *  kept in hands-free mode. None: an <audio> element, as media (and the phone's media controls show it). */
interface CallPlayer {
  play: (blob: Blob) => Promise<void>
  stop: () => void
}
let callPlayer: (() => CallPlayer | null) | null = null
export function setCallPlayer(player: (() => CallPlayer | null) | null) {
  callPlayer = player
}

/** The phone's media controls while the hub's voice plays (`media.ts`): what is said, by which session. */
function showMedia(caption: Caption | null) {
  if (!caption) return showSaying(null)
  const first = caption.pieces[0] ?? ''
  // A short one whole; a longer one its first sentence (a car's dash shows some 30 characters).
  const sentence = first.length > 30 ? (first.match(/^.*?[。！？.!?]/)?.[0] ?? first.slice(0, 30)) : first
  showSaying({ title: sentence, artist: caption.title })
}

let captionTimer: ReturnType<typeof setTimeout> | undefined

function captionDone() {
  const caption = useSpeech.getState().caption
  if (!caption) return
  useSpeech.setState({ caption: { ...caption, done: true } })
  clearTimeout(captionTimer)
  captionTimer = setTimeout(() => {
    const { caption: now, captionKept } = useSpeech.getState()
    if (now?.done && !captionKept) useSpeech.setState({ caption: null })
  }, CAPTION_MS)
}

/** The caption put away (×, a swipe). */
export function dismissCaption() {
  clearTimeout(captionTimer)
  useSpeech.setState({ caption: null, captionKept: false })
}

/** The caption kept open, or let go again (a tap). */
export function keepCaption(kept: boolean) {
  useSpeech.setState({ captionKept: kept })
  if (!kept && useSpeech.getState().caption?.done) captionDone()
}

/** The one element the hub's voice plays through, every piece: a car's media UI (the Tesla's) follows one
 *  player, and one made new for each piece left it pointing at the last (a press mid-speech reached
 *  nothing). Made on first use, its source set per piece. */
let voiceElement: HTMLAudioElement | null = null
const voiceAudio = () => (voiceElement ??= new Audio())

/** Tests: the next piece makes the element again (each test has its own stand-in Audio). */
export function forgetVoiceElement() {
  voiceElement = null
}

function playAudio(blob: Blob): Promise<void> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(blob)
    const audio = voiceAudio()
    audio.src = url
    playing = audio
    const started = performance.now()
    const at = () => ({ ms: performance.now() - started })
    const done = (ok: boolean) => () => {
      URL.revokeObjectURL(url)
      if (playing === audio) playing = null
      if (ok) resolve()
      else reject(new Error('could not play'))
    }
    // The media log: the hub's mp3 as it plays, pauses, ends or fails; Chrome may hand the buttons to it
    // and take them along when it ends, so the handlers are set again then.
    audio.onplay = () => logMedia('mp3', { ev: 'play', ...at() })
    audio.onpause = () => logMedia('mp3', { ev: 'pause', ...at() })
    // Everything else it does, too: what a press mid-speech does to it shows here (a car may pause or
    // reload the element itself instead of calling our handlers).
    for (const ev of ['playing', 'waiting', 'stalled', 'suspend', 'emptied', 'loadstart', 'seeking'] as const)
      audio[`on${ev}`] = () => logMedia('mp3', { ev, paused: audio.paused, ready: audio.readyState, ...at() })
    audio.onended = () => {
      logMedia('mp3', { ev: 'ended', ...at() })
      done(true)()
      afterOwnAudio('mp3 ended')
    }
    audio.onerror = () => {
      logMedia('mp3', { ev: 'error', code: audio.error?.code ?? null, ...at() })
      done(false)()
    }
    audio.play().catch((error: unknown) => {
      logMedia('mp3', { ev: 'play-rejected', ...errorFields(error), ...at() })
      done(false)()
    })
  })
}

interface About {
  trigger: Trigger
  /** Whose hub's voice; the session in front's when not given. */
  daemonId?: string | null
  title?: string
  kind?: Caption['kind']
  language?: string
  /** Asked again just before the sound: why it is no longer wanted, or null. */
  unwanted?: () => Unwanted | null
}

const daemonOf = (about: Pick<About, 'daemonId'>) => about.daemonId ?? useSpeech.getState().front?.daemonId ?? null

/** Nothing is said, for want of a voice: the page says why, and the log what asked for it. */
export function noVoice(why: NoVoice, about: Pick<About, 'trigger' | 'daemonId'>) {
  const daemonId = daemonOf(about)
  useSpeech.setState({ trouble: { why, daemonId } })
  logSpeech(daemonId, { trigger: about.trigger, outcome: 'blocked', why })
}

/** Puts away why something was not said. */
export function dismissTrouble() {
  useSpeech.setState({ trouble: null })
}

/**
 * Says the text (cutting off whatever was being said), in the hub's voice, in pieces, the next one fetched
 * while one plays. The one way to any speech: without a voice on the hub nothing is said and the page says
 * why, and a voice that fails midway stops there, never carried on in another. True once it sounds; false
 * when it does not (no voice, no longer wanted, or stopped meanwhile).
 */
export async function speak(text: string, about: About): Promise<boolean> {
  if (!text.trim()) return false
  if (useSpeech.getState().speaking) silence()
  const mine = ++run
  const { trigger } = about
  saying = trigger
  const daemonId = daemonOf(about)
  const log = (outcome: string, why?: string) => logSpeech(daemonId, { trigger, outcome, why })
  const voice = await findVoice(daemonId)
  if (mine !== run) return false
  if ('why' in voice) {
    saying = null
    noVoice(voice.why, about)
    return false
  }
  const queue = pieces(text)
  const language = about.language ?? languageOf(text)
  const fetchOf = (piece: string | undefined): Promise<Blob | VoiceError> | null =>
    piece ? voice.say(piece, language).catch((e: unknown) => (e instanceof VoiceError ? e : new VoiceError('failed'))) : null
  began()
  clearTimeout(captionTimer)
  const caption: Caption = { title: about.title ?? '', kind: about.kind ?? 'summary', pieces: queue, at: 0, done: false }
  useSpeech.setState({ speaking: true, caption, trouble: null })
  const over = () => {
    saying = null
    ended()
    showMedia(null)
    useSpeech.setState({ speaking: false })
    captionDone()
  }
  /** Stops here: the voice failed. */
  const fail = (why: NoVoice, sounded: boolean) => {
    over()
    useSpeech.setState({ trouble: { why, daemonId }, caption: null })
    log(sounded ? 'failed' : 'blocked', why)
  }
  let next = fetchOf(queue[0])
  const first = await next
  if (mine !== run) return false
  if (first instanceof VoiceError) {
    fail(first.why, false)
    return false
  }
  const unwanted = about.unwanted?.()
  if (unwanted) {
    over()
    dismissCaption()
    log('blocked', unwanted)
    return false
  }
  log('playing')
  void (async () => {
    for (let i = 0; i < queue.length; i++) {
      const shown = useSpeech.getState().caption
      if (shown) useSpeech.setState({ caption: { ...shown, at: i } })
      const audio = await next!
      if (mine !== run) return
      if (audio instanceof VoiceError) return fail(audio.why, true)
      next = fetchOf(queue[i + 1]) // fetched while this one plays
      try {
        const call = callPlayer?.() ?? null
        if (call) {
          // Live's call path: no media, no media controls; the phone stays in hands-free mode.
          if (i === 0) logMedia('route', { ev: 'say', path: 'webrtc', pieces: queue.length })
          await call.play(audio)
        } else {
          if (i === 0) logMedia('route', { ev: 'say', path: 'media', pieces: queue.length })
          if (i === 0) showMedia(caption)
          await playAudio(audio)
        }
      } catch {
        if (mine === run) fail('unplayed', true)
        return
      }
      if (mine !== run) return
    }
    over()
  })()
  return true
}

/** Stops what is being said, and whatever was asked for and is not said yet. */
export function stopSpeaking() {
  asks += 1
  silence()
  useSpeech.setState({ asking: null })
}

/** Ends what is being said; something asked for and still being made is said when it comes. */
function silence() {
  run += 1
  saying = null
  callPlayer?.()?.stop()
  playing?.pause()
  playing = null
  ended()
  showMedia(null)
  useSpeech.setState({ speaking: false })
  captionDone()
}

/** Live no longer listens: a turn's summary being said stops; what was asked for goes on. */
export function stopUnasked() {
  if (saying === 'summary' && useSpeech.getState().speaking) silence()
}

function markNew(key: string) {
  useSpeech.setState({ unheard: { ...useSpeech.getState().unheard, [key]: true } })
}

/** A spoken summary came (`spoken` stream frame), of `daemonId`'s hub: kept, and said when Live listens,
 *  Read aloud is on and it is about the session in front, now and still once its sound is there (it may come
 *  long after its turn, or as Live goes off), and never over something that was asked for. Else it is marked
 *  new, for Play. Only a summary that comes marks anything: with Live paused or off the page asks for none, so
 *  a turn that ends then is not marked. One that could not be made says why, then the reply's start. */
export async function heardSummary(said: Said & { error?: Problem | null }, daemonId: string, inFront: () => string | null) {
  useSpeech.setState({ last: { key: said.key, text: said.text, reply: said.reply, language: said.language } })
  const unwanted = (): Unwanted | null => {
    if (!liveListening()) return 'live not listening'
    if (!useSpeech.getState().readAloud) return 'read aloud off'
    if (said.key !== inFront()) return 'not in front'
    if (saying && saying !== 'summary') return 'saying what was asked for'
    return typeof document !== 'undefined' && document.visibilityState === 'hidden' ? 'page hidden' : null
  }
  const why = unwanted()
  if (why) {
    logSpeech(daemonId, { trigger: 'summary', outcome: 'blocked', why })
    if (said.text) markNew(said.key)
    return
  }
  const language = said.language ?? languageOf(said.text ?? said.reply ?? '')
  const about: About = { trigger: 'summary', daemonId, title: nameOf(said.key), language, unwanted }
  if (said.text) {
    if (await speak(said.text, about)) heardNow(said.key)
    else markNew(said.key)
  } else if (said.error)
    await speak(`${problemSaid(said.error, language)}. ${speakable(said.reply ?? '', language).slice(0, PIECE)}`, about)
}

/** There is nothing to read yet, said in the language of `about` (what is in front, if anything). */
export function nothingSaid(about: string): string {
  return spokenIn(languageOf(about)).nothing
}

/** Why nothing could be said, in the language spoken. */
export function problemSaid(problem: string, language: string): string {
  const words = spokenIn(language)
  return problem === 'unavailable' ? words.unavailable : problem === 'limit' ? words.limit : words.failed
}

const nameOf = (key: string) => {
  const front = useSpeech.getState().front
  return front?.key === key ? (front.name ?? '') : ''
}

function heardNow(key: string) {
  const { [key]: _, ...rest } = useSpeech.getState().unheard
  useSpeech.setState({ unheard: rest })
}

/** Says a summary of the session in front (Play), as `play.ts` found or made it. */
export async function sayFound(
  key: string,
  found: { text: string; reply: string; language?: string },
  about: { trigger: Trigger; daemonId: string },
): Promise<boolean> {
  const { text, reply, language } = found
  useSpeech.setState({ last: { key, text, reply, language } })
  const sounds = await speak(text, { ...about, title: nameOf(key), language })
  if (sounds) heardNow(key)
  return sounds
}

/** "Read all": the latest reply of the session in front, whole (no code read out). False without one. */
export function readAll(trigger: Trigger): boolean {
  const { front, last } = useSpeech.getState()
  const reply = front?.reply ?? (last && last.key === front?.key ? last.reply : null)
  if (!reply) return false
  const language = languageOf(reply)
  newAsk() // a summary still being made for Play does not cut this off
  void speak(speakable(reply, language), { trigger, title: front?.name ?? '', kind: 'reply', language }).then((sounds) => {
    if (sounds && front) heardNow(front.key)
  })
  return true
}
