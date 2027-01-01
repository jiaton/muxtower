import { newer } from '@/lib/app-update'
import type { NodeInfo } from '@/lib/api/types'

/** The first version of muxtower on a joined computer that ends the keys it gave its hub's devices once it is removed
 *  (`daemon/src/muxtower/nodes/direct_keys.py`). Set at the release. */
export const KEYS_END_SINCE = '0.1.413'

/** What removing a joined computer does, and, where its keys do not end at once, when they do. A version that is not
 *  known, or no release, counts as older: what may stay is said rather than left out. */
export function removalWords({ online, version }: { online: boolean; version?: NodeInfo['version'] }) {
  const ends = version === KEYS_END_SINCE || newer(version, KEYS_END_SINCE)
  const older = online ? 'It runs an older muxtower' : 'It runs an older muxtower and it is offline'
  return {
    what:
      "Its sessions leave the lists, and it can only join again with a new code. This hub's devices lose their direct access to it. " +
      'A device paired with the computer itself keeps its access: end it there, in its own paired devices.',
    when: !ends
      ? `${older}: direct access ends only once it is updated.`
      : online
        ? null
        : 'It is offline: direct access ends when it next connects.',
  }
}
