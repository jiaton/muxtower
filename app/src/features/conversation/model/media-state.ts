import { ApiError } from '@/lib/api/client'

/** Why a picture or video cannot show, as its thumbnail and large view say it:
 *  - `hidden`: nothing at all: the daemon does not show it (404, before it ever showed);
 *  - `notMedia`: "Not a picture or video": by its content, whatever its name says (415);
 *  - `gone`: "File no longer there": deleted since (410), or a 404 after it once showed;
 *  - `tooLarge`: "Too large to show" (413, over 25 MB);
 *  - `elsewhere`: "Its files are on another machine" (409 `files_elsewhere`): one no daemon here reads, so not
 *    offered again;
 *  - `unreachable`: its machine cannot be reached now (any other 409): offered again;
 *  - `failed`: anything else ("not available"). */
export type MediaProblem = 'hidden' | 'notMedia' | 'gone' | 'tooLarge' | 'elsewhere' | 'unreachable' | 'failed'

export function mediaProblem(error: unknown, shownBefore: boolean): MediaProblem {
  const status = error instanceof ApiError ? error.status : 0
  if (status === 404) return shownBefore ? 'gone' : 'hidden'
  if (status === 410) return 'gone'
  if (status === 413) return 'tooLarge'
  if (status === 415) return 'notMedia'
  if (error instanceof ApiError && error.conflict?.code === 'files_elsewhere') return 'elsewhere'
  if (status === 409) return 'unreachable'
  return 'failed'
}

/** Whether a failure says nothing of the file itself (its machine away, the network): what was shown stays. */
export const isPassing = (error: unknown) => ['unreachable', 'failed'].includes(mediaProblem(error, true))

/** What a problem says, quietly; none for `hidden`. */
export const PROBLEM_TEXT: Record<Exclude<MediaProblem, 'hidden' | 'failed'>, string> = {
  notMedia: 'Not a picture or video',
  gone: 'File no longer there',
  tooLarge: 'Too large to show',
  elsewhere: 'Its files are on another machine',
  unreachable: "Its machine can't be reached",
}
