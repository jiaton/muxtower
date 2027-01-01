import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { MetaLine, StateText } from '@/components/ui/meta-line'
import { PaneHeader } from '@/components/ui/pane'
import { ProjectInk } from '@/components/ui/project-hue'
import { stateLabel } from '@/lib/agent-state'
import type { Session } from '@/lib/api/types'
import { PHONE_QUERY, useMediaQuery } from '@/lib/use-media-query'
import { useProjectHue } from '../api/use-project-colours'
import { headerTags } from '../model/details'
import { STANDING_LABEL, projectGroupOf, standingOf } from '../model/facets'
import { SessionDetails } from './session-details'
import { StateBadge } from './state-badge'
import { StreamMark } from './stream-mark'

/** How each fact gives way on a narrow header, each cut with an ellipsis, never wrapped: the role and the
 *  machine at most a few words wide; as room runs out the project gives way first (a far larger shrink
 *  factor, so the others hardly move until it is at its least), then the role and the machine, each down to
 *  a letter (on a phone a long state, "Has a question", can leave them that little); past that the line is
 *  cut at its end. On a phone the role gives way first: what of the line is left is more the project's. The state, first on a phone, never shrinks; the ⓘ, after the line, always shows. */
const FIT = {
  role: 'min-w-5 max-w-28 shrink truncate', // a letter and the ellipsis
  project: 'min-w-7 shrink-100', // its dot, a letter and the ellipsis
  machine: 'min-w-5 max-w-28 shrink truncate',
} as const
const FIT_PHONE = { ...FIT, role: 'min-w-5 max-w-28 shrink-100 truncate', project: 'min-w-7 shrink' } as const

/** The top of a session page, on the header grid (`components/ui/header-grid.tsx`): in its lead zone what
 *  shows the panes the layout hides (`zone`, from the page; none while they show); then the title block,
 *  one left edge for both lines: the name and its state, and under them, as plain text parted by "·", its
 *  role's name, project (its hue's dot and ink) and machine (one it lacks left out), then an ⓘ that opens
 *  every other fact about it (`SessionDetails`); and the page's actions. On a phone the machine is left out
 *  (the ⓘ says it) and the state is the first word of the second line, in its colour, so the name has the
 *  first line to itself.
 *
 *  A `clock` stands before the ⓘ; on a phone at the end of the first line instead, where the name gives way to
 *  it, so the role and the project keep their room. The bar is too low for two touch areas one over the other: there the ⓘ goes
 *  to the second line's far end, and the clock ends before it. */
export function SessionHeader({
  daemonId,
  session,
  zone,
  clock,
  actions,
}: {
  daemonId: string
  session: Session
  zone?: ReactNode
  /** When its next trigger runs (`HeaderClock`). */
  clock?: ReactNode
  actions?: ReactNode
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  // On a phone the machine is left out of the line (the ⓘ still says it): the state takes its room.
  const tags = headerTags(session).filter((t) => !(phone && t.key === 'machine'))
  const fit = phone ? FIT_PHONE : FIT
  const grouped = projectGroupOf(session) // where it belongs, when a project (`belongs.ts`' first step): its colour's key
  const hue = useProjectHue(grouped)
  const kind = session.needs_attention ? session.pending?.kind : null
  const standing = standingOf(session)
  const other = standing && STANDING_LABEL[standing]
  const state = other ? <Badge>{other}</Badge> : <StateBadge state={session.state} kind={kind} />
  const name = (
    <>
      {/* With a mouse, over the ⓘ's uppermost edge: its text is selected to the last px. */}
      <h1 className="min-w-0 truncate pointer-fine:relative pointer-fine:z-1">{session.name}</h1>
      {phone ? null : state}
      <StreamMark daemonId={daemonId} />
    </>
  )
  return (
    <PaneHeader
      component="session header"
      size="compact"
      swipes
      zone={zone}
      title={phone && clock ? <NameAndClock clock={clock}>{name}</NameAndClock> : name}
      subtitle={
        <MetaLine
          data-component="session meta"
          className="pt-0.5"
          trailingAtEnd={phone && !!clock}
          trailing={
            <>
              {phone || !clock ? null : <span className="mr-3 flex">{clock}</span>}
              <SessionDetails daemonId={daemonId} session={session} />
            </>
          }
        >
          {phone ? (
            <StateText key="state" state={other ? undefined : session.state}>
              {other ?? stateLabel(session.state, kind)}
            </StateText>
          ) : null}
          {tags.map((t) =>
            t.key === 'project' ? (
              <ProjectInk key={t.key} data-tag={t.key} title={t.title} hue={t.text === grouped ? hue : null} className={fit.project}>
                {t.text}
              </ProjectInk>
            ) : (
              <span key={t.key} data-tag={t.key} title={t.title} className={fit[t.key]}>
                {t.text}
              </span>
            ),
          )}
        </MetaLine>
      }
      actions={actions}
    />
  )
}

/** A phone's first line with the clock: the name gives way to it, down to a few letters. Where not even those would
 *  fit beside it (a narrow phone with large text), no clock: the session's menu has its triggers too. */
function NameAndClock({ clock, children }: { clock: ReactNode; children: ReactNode }) {
  return (
    <div className="@container flex min-w-0 flex-1 items-center gap-2">
      {children}
      {/* The room after it is the ⓘ's touch area, which reaches up into this line. */}
      <span className="flex shrink-0 pr-10 @max-[9rem]:hidden">{clock}</span>
    </div>
  )
}
