import { Link } from '@tanstack/react-router'
import { GitFork, MessageSquareText } from 'lucide-react'
import { useState } from 'react'
import { ink } from '@/components/ui/intents'
import { LineToggle, ListLine } from '@/components/ui/list-line'
import { StatusIcon } from '@/components/ui/status-icon'
import { cn } from '@/lib/cn'
import { needsYou } from '@/lib/needs-you'
import { isAssistant } from '../model/facets'
import type { RowNode } from '../model/list'
import { lineOf, type RowContext } from './session-row'
import { SideChatList } from './side-chats'

/** What a button on the line is, how many it holds and what a press does, in words. */
const wordsOf = (what: string, count: number, unread: number, open: boolean) =>
  `${count} ${what}${count === 1 ? '' : 's'}${unread ? `, ${unread} unread` : ''}, ${open ? 'hide' : 'show'}`

/** A session of the chosen tab's team, in one line: its state, name, what it holds and its role; what it asks on a second
 *  one. It is answered in the session, never here: no button of the request is drawn. The name comes first: beside two
 *  buttons there is no role. */
export function SessionLine({ node, context, toggleForks }: { node: RowNode; context: RowContext; toggleForks: () => void }) {
  const { entry, sideChats, forkCount, forkUnread, forksOpen } = node
  const { daemon, session } = entry
  const [chatsOpen, setChatsOpen] = useState(false)
  const line = lineOf(entry)
  const unread = sideChats?.filter((e) => e.session.unread).length ?? 0
  return (
    <ListLine
      nested={context.nested}
      dim={session.offline}
      marks={
        <>
          {context.nested ? <GitFork aria-label="Fork" className={cn(ink.quiet, 'size-3.5 shrink-0')} /> : null}
          <StatusIcon state={session.state} assistant={isAssistant(session)} unread={session.unread} />
        </>
      }
      strong={session.unread || needsYou(session)}
      link={
        <Link
          to="/d/$daemonId/s/$sessionId"
          params={{ daemonId: daemon.id, sessionId: session.id }}
          search={true}
          replace={context.replace}
          data-row-link
        >
          <span data-row-name>{session.name}</span>
        </Link>
      }
      note={sideChats && forkCount ? undefined : session.team_role?.trim()}
      second={line?.asking ? line.text : undefined}
      under={chatsOpen && sideChats ? <SideChatList entries={sideChats} replace={context.replace} /> : null}
    >
      {sideChats || forkCount ? (
        <>
          {sideChats ? (
            <LineToggle
              icon={<MessageSquareText />}
              count={sideChats.length}
              label={wordsOf('side chat', sideChats.length, unread, chatsOpen)}
              unread={unread > 0}
              open={chatsOpen}
              onToggle={() => setChatsOpen(!chatsOpen)}
            />
          ) : null}
          {forkCount ? (
            <LineToggle
              icon={<GitFork />}
              count={forkCount}
              label={wordsOf('fork', forkCount, forkUnread, forksOpen)}
              unread={forkUnread > 0}
              open={forksOpen}
              onToggle={node.forksAsking ? undefined : toggleForks}
            />
          ) : null}
        </>
      ) : null}
    </ListLine>
  )
}
