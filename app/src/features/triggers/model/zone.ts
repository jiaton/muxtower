/** Zones and their clocks: a timer's times are by the clock of its plan's zone, which need not be this device's. */

/** A moment as `zone`'s calendar and clock say it: "2027-01-04" and "16:20". The day is one `Date` reads in any year: a date
 *  field gives "0002-01-04" on the way to 2027, and takes years up to 9999, whose last evening is in the next elsewhere. */
export function wallClock(at: number, zone: string): { day: string; time: string } {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(at) // prettier-ignore
  const of = (type: string) => parts.find((p) => p.type === type)!.value
  const year = of('year')
  const whole = year.length > 4 ? `+${year.padStart(6, '0')}` : year.padStart(4, '0')
  return { day: `${whole}-${of('month')}-${of('day')}`, time: `${of('hour')}:${of('minute')}` }
}

/** The day after "2027-01-04" by the calendar. */
export function dayAfter(day: string): string {
  const at = new Date(`${day}T12:00:00Z`)
  at.setUTCDate(at.getUTCDate() + 1)
  return at.toISOString().slice(0, 10)
}

/** What `zone`'s clock is ahead of UTC at `at`, in minutes; null for a zone this browser does not know. */
function offsetOf(zone: string, at: number): number | null {
  try {
    const parts = new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' }).formatToParts(at)
    const m = /([+-])(\d\d):(\d\d)/.exec(parts.find((p) => p.type === 'timeZoneName')?.value ?? '')
    return m ? (m[1] === '-' ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 0
  } catch {
    return null
  }
}

const HALF_A_YEAR = 182 * 86_400_000
const sameClocks = new Map<string, boolean>()
/** Whether two zones' clocks say the same, now and half a year on (so summer time counts). */
export function sameClock(a: string, b: string, now: number): boolean {
  if (a === b) return true
  const key = `${a} ${b}`
  let same = sameClocks.get(key)
  if (same === undefined) {
    same = [now, now + HALF_A_YEAR].every((at) => offsetOf(a, at) !== null && offsetOf(a, at) === offsetOf(b, at))
    sameClocks.set(key, same)
  }
  return same
}

/** The reader's own zone. */
export const here = () => Intl.DateTimeFormat().resolvedOptions().timeZone
const known = new Map<string, boolean>()
/** Whether this browser has a clock for `zone`: an older one lacks those renamed since. Asked once for each: a line asks
 *  several times as it is drawn. */
export function isKnown(zone: string): boolean {
  let has = known.get(zone)
  if (has === undefined) known.set(zone, (has = offsetOf(zone, 0) !== null))
  return has
}
/** A zone this browser can read: this one, else its own. */
export const readable = (zone: string | null | undefined) => (zone && isKnown(zone) ? zone : (here() ?? 'UTC'))
/** "Europe/Berlin" as "Berlin". */
export const cityOf = (zone: string) => zone.split('/').at(-1)!.replaceAll('_', ' ')

/** The city a form names beside its times: only where that zone's clock is not the reader's. */
export const zoneNote = (zone: string | null | undefined, now: number, reader = here()) =>
  zone && !sameClock(zone, reader, now) ? cityOf(zone) : null

/** Whose clock a form's time is by, where that must be said. One on days goes by its zone's, whatever this browser knows of
 *  it; a moment in a zone it has no clock for is shown, and sent, by this device's. */
export function clockNote(zone: string | null | undefined, kind: 'moment' | 'days', now: number, reader = here()): string | null {
  return kind === 'moment' && zone && !isKnown(zone) ? cityOf(readable(zone)) : zoneNote(zone, now, reader)
}

/** The moment `zone`'s clock says `time` on `day`; null for a zone this browser does not know. Twice: the first guess may
 *  lie on the other side of a clock change. */
export function momentAt(day: string, time: string, zone: string): number | null {
  const said = Date.parse(`${day}T${time}:00Z`)
  const guess = offsetOf(zone, said)
  if (guess === null) return null
  return said - offsetOf(zone, said - guess * 60_000)! * 60_000
}
