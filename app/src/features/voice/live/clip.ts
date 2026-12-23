import type { Target } from './pipeline'

/**
 * The one clip Live keeps: speech that could not be transcribed for now, so that the owner can send it again
 * (`LivePipeline.retry`) or drop it. In this page's memory only, as samples (a Blob may be written to disk by
 * the browser): never stored, logged or kept on the daemon. No piece of it is kept longer than KEEP_MS.
 */
export const KEEP_MS = 5 * 60_000
export const RATE = 16000 // the VAD's audio: 16 kHz mono
export const MAX_SEGMENT_S = 110 // the daemon takes up to ~2 minutes of WAV: a longer monologue goes in parts
export const MAX_CLIP_BYTES = MAX_SEGMENT_S * RATE * 2 // 3.5 MB: one request's worth, so one segment always fits
const HEADER = 44

/** One segment of it: its samples (16-bit PCM), how long was spoken, and since when it is kept. */
export interface Piece {
  pcm: Uint8Array<ArrayBuffer>
  ms: number
  at: number
}

export interface Clip {
  target: Target
  pieces: Piece[]
}

export const sameTarget = (a: Target, b: Target) => a.daemonId === b.daemonId && a.sessionId === b.sessionId
export const spokenMs = (clip: Clip) => clip.pieces.reduce((n, p) => n + p.ms, 0)
const size = (pieces: Piece[]) => pieces.reduce((n, p) => n + p.pcm.length, 0)

/** `clip` with a piece more; a clip of another session is replaced. `fits`: false when there was no room, and it
 *  is as it was. */
export function withPiece(clip: Clip | null, target: Target, piece: Piece): { clip: Clip; fits: boolean } {
  if (!clip || !sameTarget(clip.target, target)) return { clip: { target, pieces: [piece] }, fits: true }
  if (size(clip.pieces) + piece.pcm.length > MAX_CLIP_BYTES) return { clip, fits: false }
  return { clip: { target, pieces: [...clip.pieces, piece] }, fits: true }
}

/** `clip` without some of its pieces; null when none is left. */
export function without(clip: Clip | null, gone: (piece: Piece) => boolean): Clip | null {
  const pieces = clip?.pieces.filter((p) => !gone(p)) ?? []
  return clip && pieces.length ? { ...clip, pieces } : null
}

/** The samples of a segment's WAV. */
export const pcmOf = async (audio: Blob) => new Uint8Array(await audio.slice(HEADER).arrayBuffer())

/** 16-bit mono PCM as one WAV. */
export function wavOf(pcm: Uint8Array<ArrayBuffer>[], rate = RATE): Blob {
  const bytes = pcm.reduce((n, p) => n + p.length, 0)
  const head = new DataView(new ArrayBuffer(HEADER))
  const text = (at: number, s: string) => [...s].forEach((c, i) => head.setUint8(at + i, c.charCodeAt(0)))
  text(0, 'RIFF')
  head.setUint32(4, 36 + bytes, true)
  text(8, 'WAVE')
  text(12, 'fmt ')
  head.setUint32(16, 16, true)
  head.setUint16(20, 1, true) // PCM
  head.setUint16(22, 1, true) // mono
  head.setUint32(24, rate, true)
  head.setUint32(28, rate * 2, true)
  head.setUint16(32, 2, true)
  head.setUint16(34, 16, true)
  text(36, 'data')
  head.setUint32(40, bytes, true)
  return new Blob([head, ...pcm], { type: 'audio/wav' })
}
