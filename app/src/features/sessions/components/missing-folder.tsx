import { useEffect, useRef } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { ApiError } from '@/lib/api/client'

/** Whether a start was refused only because its folder is missing, and may be created there. */
export const isFolderMissing = (error: Error | null) => error instanceof ApiError && error.conflict?.code === 'directory_missing'

/** Asks before a missing folder is created: `path` is the whole path that was asked for. It comes at the end of a
 *  form that scrolls: brought into view whole, its buttons too. */
export function MissingFolder({
  path,
  disabled = false,
  onCreate,
  onCancel,
}: {
  path: string
  /** Nothing can start now (as the form's own Start says). */
  disabled?: boolean
  onCreate: () => void
  onCancel: () => void
}) {
  const question = useRef<HTMLDivElement>(null)
  useEffect(() => {
    void question.current?.scrollIntoView?.({ block: 'nearest' }) // never returned: a promise in newer browsers, no cleanup
  }, [])
  return (
    <Banner tone="warning">
      <div ref={question} className="flex min-w-0 scroll-my-4 flex-col items-start gap-2">
        <p>
          The folder <code className="break-all">{path}</code> does not exist. Create it and start?
        </p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" disabled={disabled} onClick={onCreate}>
            Create and start
          </Button>
          <Button size="sm" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        </div>
      </div>
    </Banner>
  )
}
