import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { Check, Eye, X } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import { ink } from '@/components/ui/intents'
import type { PendingAction } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { onFontsLoaded } from '@/lib/fonts'
import { useAnswerState, useApprove, useDeny } from '../api/use-approval'
import { promptIdOf } from '../model/prompt-id'
import { cutShort, offersApprove, opensToReview, requestText } from '../model/request-cut'

interface Place {
  daemonId: string
  sessionId: string
  /** The session opened takes the page's place in the history (from the list's drawer). */
  replace?: boolean
}

/** For a list row: what is asked, on up to four lines, then approve with the usual choice, or deny, without opening the
 *  session. Only when there is a usual choice (`offersApprove`); a question needs the session open. What is not all there to
 *  read is not approved here: "Open to review" stands in approve's place (`opensToReview`), and opens the session with it.
 *  `ready`: `usePromptReady`. */
export function QuickApproval({ pending, ready = true, ...place }: Place & { pending: PendingAction; ready?: boolean }) {
  const { daemonId, sessionId } = place
  const approve = useApprove(daemonId, sessionId, pending)
  const deny = useDeny(daemonId, sessionId, pending)
  const { under: busy, isUnder, error } = useAnswerState(daemonId, sessionId, pending)
  const text = requestText(pending)
  const [drawn, setDrawn] = useState<{ text: string; fits: boolean } | null>(null)
  const choice = offersApprove(pending) ? pending.options?.find((o) => o.key === pending.recommended) : undefined
  if (!choice) return null
  const fits = drawn !== null && drawn.text === text && drawn.fits // not measured yet, or another text was: not known to fit
  // Either button alike: a label wraps inside it, Deny beside it, so that the row does not move as one takes the other's place.
  const way = 'h-auto min-h-8 min-w-0 shrink py-1 text-left whitespace-normal'
  return (
    <div className="flex flex-col gap-2">
      {text === null ? null : <RequestLines {...place} text={text} code={isCode(pending)} onDrawn={(fits) => setDrawn({ text, fits })} />}
      <div className="flex items-start gap-2">
        {opensToReview(pending, fits) ? (
          <OpenToReview {...place} pending={pending} className={way} />
        ) : (
          <Button
            size="sm"
            variant="approve"
            disabled={busy || !ready}
            onClick={() => !isUnder() && approve.mutate(choice.key)}
            className={way}
          >
            <Check /> <span className="min-w-0 wrap-anywhere">{choice.label}</span>
          </Button>
        )}
        {pending.can_deny === false ? null : (
          <Button size="sm" variant="outline" disabled={busy || !ready} onClick={() => !isUnder() && deny.mutate()}>
            <X /> Deny
          </Button>
        )}
      </div>
      {error ? <span className={ink.noteDanger}>{error.message}</span> : null}
    </div>
  )
}

/** Machine text (a command, a path), not prose: what a tool is to do, or a folder to trust. */
const isCode = ({ state, kind }: PendingAction) => (state === 'needs_permission' || state === 'needs_trust') && (!kind || kind === 'tool')

/** The request as it came, wrapped, at most four lines of it. It fits when it is no taller than it shows, within half a line; told
 *  before the first paint, and again when its text, its width or its font changes. Not laid out (in a shut drawer): not told. A tap
 *  on it opens the session, as the row does. */
function RequestLines({
  daemonId,
  sessionId,
  replace,
  text,
  code,
  onDrawn,
}: Place & { text: string; code: boolean; onDrawn: (fits: boolean) => void }) {
  const ref = useRef<HTMLAnchorElement>(null)
  const tell = useRef(onDrawn)
  useLayoutEffect(() => void (tell.current = onDrawn))
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    let told: boolean | null = null
    const over = () => el.scrollHeight - el.clientHeight > el.clientHeight / LINES / 2
    const measure = () => {
      const words = el.firstChild!
      words.nodeValue = text // the whole of it is what fits or not
      const fits = el.clientHeight > 0 ? !over() : null
      if (fits === false) {
        // As much of it as there is room for, with an ellipsis of ours: the browser's stands after a full stop as well ("….").
        let [room, most] = [0, text.length]
        while (room < most) {
          const mid = Math.ceil((room + most) / 2)
          words.nodeValue = cutShort(text.slice(0, mid))
          if (over()) most = mid - 1
          else room = mid
        }
        words.nodeValue = room ? cutShort(text.slice(0, room).replace(/[\uD800-\uDBFF]$/, '')) : text
      }
      if (fits !== null && fits !== told) tell.current(fits)
      told = fits
    }
    measure()
    const stopFonts = onFontsLoaded(measure)
    const watch = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure)
    watch?.observe(el)
    return () => {
      watch?.disconnect()
      stopFonts()
    }
  }, [text, code])
  return (
    <Link
      ref={ref}
      to="/d/$daemonId/s/$sessionId"
      params={{ daemonId, sessionId }}
      search={true}
      replace={replace}
      tabIndex={-1} // the row's own link is the one the keyboard goes to
      data-row-request
      className={cn('line-clamp-4 wrap-anywhere whitespace-pre-wrap', code ? ink.codeSmall : ink.body)}
    >
      {text}
    </Link>
  )
}
/** As many as `line-clamp-4` shows. */
const LINES = 4

/** Opens the session with this request in front (`useReview`), also where it is open already. */
function OpenToReview({ daemonId, sessionId, replace, pending, className }: Place & { pending: PendingAction; className: string }) {
  const navigate = useNavigate()
  const router = useRouter()
  const open = () => {
    const to = { to: '/d/$daemonId/s/$sessionId', params: { daemonId, sessionId } } as const
    const here = router.latestLocation.pathname === router.buildLocation(to).pathname
    const review = { prompt: promptIdOf(pending), at: Date.now() }
    void navigate({ ...to, search: true, replace: replace || here, state: { review } })
  }
  return (
    <Button size="sm" variant="outline" onClick={open} className={className}>
      <Eye /> Open to review
    </Button>
  )
}
