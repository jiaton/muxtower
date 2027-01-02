/** What a session asks, as lines with its choices under them. The request is whole: a long one is read to its end before
 *  anything can be chosen (`session.ts`); of one that is not all there, only Deny is offered here. */
import { BODY_LINES, MAX_TEXT_BYTES, TEXT_WIDTH } from '@/display/limits'
import { fit, marked, utf8Bytes, width, wrap } from '@/display/text'
import type { PendingAction } from '@/hub/types'

/** A request of more lines than this is read first. */
const SHORT_LINES = 4
/** What the body of a page may take of a text container, its header and footer beside it. */
const PAGE_BYTES = MAX_TEXT_BYTES - 200
export const MARK = width('> ')
/** After the option the hub picks when none is given (`pending.recommended`). */
const SUGGESTED = '(suggested)'
export const DENY = ':deny'
const SAID = { cut: 'Cut: review in the app', unknown: 'Not known here: review in the app' } as const

export interface Choice {
  key: string
  label: string
  /** Its first line and its last one. */
  line: number
  end: number
}

export interface Asked {
  lines: string[]
  choices: Choice[]
  /** How many of the lines, from the first, are the request. */
  length: number
  /** To be read to its end before a choice. */
  long: boolean
  /** Not all of it is here: nothing but Deny. */
  cut: boolean
}

export interface Offer {
  key: string
  label: string
  /** Before its label: a box to tick. */
  before?: string
  suggested?: boolean
}

/** Why a request cannot be judged here: a part of it was left out, or nothing of it is known. The app's rule
 *  (`request-cut.ts` there), and its test's cases. */
export function leftOut({ detail, detail_left_out, detail_is_notice }: PendingAction): 'cut' | 'unknown' | null {
  const text = detail?.trimEnd()
  if (!text?.trim() || detail_is_notice) return 'unknown'
  return detail_left_out || text.endsWith('…') ? 'cut' : null
}

/** An option whole, over as many lines as it takes. */
function optionLines({ label, before = '', suggested }: Offer): string[] {
  const room = TEXT_WIDTH - MARK
  const lines = wrap(marked(before + label), room)
  if (!lines.length) lines.push('')
  if (!suggested) return lines
  const last = `${lines[lines.length - 1]}  ${SUGGESTED}`
  return width(last) <= room ? [...lines.slice(0, -1), last] : [...lines, SUGGESTED]
}

const fitsPages = (lines: string[]) => lines.every((_, i) => utf8Bytes(lines.slice(i, i + BODY_LINES).join('\n')) <= PAGE_BYTES)

/** `text`, then `offers`, or Deny alone where it cannot be judged by them (`why`), or they by themselves. */
export function asked(text: string, offers: Offer[], why: 'cut' | 'unknown' | null, canDeny: boolean): Asked {
  const lines = wrap(marked(text), TEXT_WIDTH)
  const options = offers.map((offer) => ({ offer, lines: optionLines(offer) }))
  const long = lines.length > SHORT_LINES
  const no = why ?? (options.some((o) => o.lines.length > BODY_LINES) || !fitsPages(lines) ? 'cut' : null)
  if (no) lines.push(SAID[no])
  const length = lines.length
  const choices: Choice[] = []
  for (const { offer, lines: own } of no ? (canDeny ? [{ offer: { key: DENY, label: 'Deny' }, lines: ['Deny'] }] : []) : options) {
    choices.push({ key: offer.key, label: offer.label, line: lines.length, end: lines.length + own.length - 1 })
    lines.push(...own)
  }
  return { lines, choices, length, long, cut: no !== null }
}

/** A tool call, or a dialog of the agent's own: the tool and what it would run, then its options, the suggested one marked. */
export function promptLayout(pending: PendingAction, answering: boolean): Asked {
  const why = leftOut(pending)
  const tool = pending.tool_name && !answering ? `${pending.tool_name.toUpperCase()}  ` : ''
  const options = pending.options ?? []
  const offers = options.map(({ key, label }) => ({ key, label, suggested: key === pending.recommended && options.length > 1 }))
  const it = asked(tool + (why === 'unknown' ? '' : pending.detail), offers, why, pending.can_deny !== false)
  if (pending.more_choices && !it.cut) it.lines.push(fit('More choices in the terminal', TEXT_WIDTH))
  return it
}
