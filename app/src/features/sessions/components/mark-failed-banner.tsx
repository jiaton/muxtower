import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { useMarkFailed } from '../mark-failed-store'

/** Says that a mark on a session could not be saved (it is back as it was), until dismissed or another mark is set. */
export function MarkFailedBanner() {
  const said = useMarkFailed((s) => s.said)
  const say = useMarkFailed((s) => s.say)
  if (!said) return null
  return (
    <Banner
      tone="error"
      className="m-2 mb-0"
      action={
        <Button variant="ghost" size="sm" onClick={() => say(null)}>
          Dismiss
        </Button>
      }
    >
      <span className="min-w-0 flex-1">{said}</span>
    </Banner>
  )
}
