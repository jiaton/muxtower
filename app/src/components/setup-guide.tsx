import { X } from 'lucide-react'
import { useNavigate } from '@tanstack/react-router'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'

/** The setting to change, and the page of Settings it is on. */
export interface SettingPlace {
  category: string
  setting: string
}

/** Where a feature cannot work for want of something set up: why, and one press to the setting (Settings
 *  opens on it). No `place` when no setting changes it. Never takes a key or a token itself. */
export function SetupGuide({ children, place, onDismiss }: { children: string; place?: SettingPlace; onDismiss: () => void }) {
  const navigate = useNavigate()
  const open = ({ category, setting }: SettingPlace) => {
    onDismiss()
    void navigate({ to: '/settings/$category', params: { category }, search: { focus: setting } })
  }
  return (
    <Banner
      tone="warning"
      action={
        <Button variant="ghost" size="icon-sm" aria-label="Dismiss" onClick={onDismiss}>
          <X />
        </Button>
      }
    >
      <span className="min-w-0 flex-1">{children}</span>
      {place ? (
        <Button variant="secondary" size="sm" onClick={() => open(place)}>
          Open settings
        </Button>
      ) : null}
    </Banner>
  )
}
