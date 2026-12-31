import { alike } from '@/lib/api/conversation'
import type { ConversationItem } from '@/lib/api/types'

/** Which of the items `now` is `item` of `old`, the conversation numbered anew since: the one of its kind and words, as
 *  many of these from the end as it was; the nearest, where there are fewer. Undefined: none is. */
export function sameItemIn(old: ConversationItem[], item: ConversationItem, now: ConversationItem[]): ConversationItem | undefined {
  const same = now.filter((i) => alike(i, item))
  const later = old.slice(old.indexOf(item) + 1).filter((i) => alike(i, item)).length
  return same.at(-1 - later) ?? same[0]
}
