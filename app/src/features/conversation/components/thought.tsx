import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Chevron, Spinner } from '@/components/ui/indicators'
import { ink, look } from '@/components/ui/intents'
import { Markdown } from '@/components/ui/markdown'
import { ApiError } from '@/lib/api/client'
import type { ConversationItem } from '@/lib/api/types'
import { useThought } from '../api/use-thought'
import type { ConversationSource, Opened } from './conversation-items'

const whyNot = (error: Error) =>
  error instanceof ApiError && error.status === 404 ? 'This thought is no longer kept.' : `Could not be read: ${error.message}`

/** What the agent thought before it went on, as one quiet line of it. All of it is asked for when it is opened. */
export function Thought({ item, source, opened = false, onToggle }: { item: ConversationItem; source?: ConversationSource } & Opened) {
  const [open, setOpen] = useState(opened)
  const whole = useThought(source, item, open)
  return (
    <div>
      <Button
        variant="plain"
        aria-expanded={open}
        onClick={() => {
          setOpen(!open)
          onToggle?.(!open)
        }}
        className={`${ink.quietAction} flex max-w-full items-start gap-1.5 text-left`}
      >
        <span className="min-w-0 truncate">Thought · {item.text}</span>
        <Chevron open={open} className="mt-0.5 size-4" />
      </Button>
      {open ? (
        <div className={`${look.rule.left} ${ink.quiet} mt-2 pl-3`}>
          {whole.data ? <Markdown>{whole.data.text}</Markdown> : null}
          {whole.data?.cut ? <p className={ink.meta}>Cut short: only its beginning is kept.</p> : null}
          {whole.isFetching && !whole.data ? <Spinner label="Loading the thought" /> : null}
          {whole.error ? <p className={ink.meta}>{whyNot(whole.error)}</p> : null}
        </div>
      ) : null}
    </div>
  )
}
