import { Link } from '@tanstack/react-router'
import { SettingLink } from '@/components/ui/setting-link'
import { useAllTriggers } from '../api/session-index'
import { countOf, needsOwner } from '../model/order'

/** The settings' one line on triggers: how many, how many need the owner, and the way to their page. */
export function TriggersLink() {
  const { entries } = useAllTriggers()
  const needs = entries.filter((e) => needsOwner(e.trigger)).length
  const count = countOf(entries)
  return (
    <SettingLink
      label="Triggers"
      value={count ? [count, needs ? `${needs} need${needs === 1 ? 's' : ''} you` : ''].filter(Boolean).join(', ') : undefined}
      link={<Link to="/triggers" aria-label="Triggers" />}
    />
  )
}

/** Some hub has timers, so triggers have a page of their own. */
export const useTriggersPage = () => useAllTriggers().shown
