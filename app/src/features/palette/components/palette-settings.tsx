import { lazy, Suspense } from 'react'
import { ink } from '@/components/ui/intents'
import type { FoundSetting } from '@/features/settings/components/found-settings'
import { optionalImport } from '@/lib/optional-import'
import { SETTINGS_SHOWN } from '../model/palette'

// Settings' search brings all of Settings' code: loaded once something is typed; without it, no settings are found.
const FoundSettings = lazy(
  async () => (await optionalImport(() => import('@/features/settings/components/found-settings'))) ?? { default: () => null },
)

/** Finds settings for the palette (`onFound`), drawing nothing: rendered only while something is typed. */
export function PaletteSettings({ query, onFound }: { query: string; onFound: (found: FoundSetting[]) => void }) {
  return (
    <Suspense fallback={null}>
      <FoundSettings query={query} max={SETTINGS_SHOWN} onFound={onFound} />
    </Suspense>
  )
}

/** A setting and where it is, as Settings' own search shows it. */
export function SettingItem({ label, where }: { label: string; where: string }) {
  return (
    <div className="flex min-w-0 flex-col">
      <span className={`${ink.body} truncate`}>{label}</span>
      <span className={`${ink.meta} truncate`}>{where}</span>
    </div>
  )
}
