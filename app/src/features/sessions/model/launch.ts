import type { RuntimeInfo } from '@/lib/api/types'

/** Extra arguments as typed, split as a shell would (quotes keep spaces): what the agent gets. */
export function splitArgs(text: string): string[] {
  return [...text.matchAll(/"([^"]*)"|'([^']*)'|(\S+)/g)].map((m) => m[1] ?? m[2] ?? m[3])
}

/** The mode a new session is asked to start in: none sent means the configured default. */
export const AGENTS_OWN = 'agent'

/** What a request says of the model or the effort: what the dialog shows (the pick, else the one remembered). Nothing at the
 *  agent's default, but '' when that was picked over a remembered one, which it forgets. */
export const said = (picked: string | null, remembered: string | null | undefined): string | undefined =>
  (picked ?? remembered ?? '').trim() || (picked !== null && remembered ? '' : undefined)

/** Whether arguments give one of `options` already, as the daemon reads them (`has_option`, sessions/launch.py): `--model x`,
 *  `--model=x`, `-mx`, or a bare name as a config key (`-c name=x`, `-cname=x`). */
export function setsOption(args: string[], options: string[] = []): boolean {
  const gives = (arg: string, flag: string) =>
    arg === flag
      ? ''
      : arg.startsWith(`${flag}=`)
        ? arg.slice(flag.length + 1)
        : flag.length === 2 && arg.startsWith(flag)
          ? arg.slice(2)
          : null
  return args.some(
    (arg, i) =>
      options.some((o) => o.startsWith('-') && gives(arg, o) !== null) ||
      ['-c', '--config'].some((flag) => {
        const key = (gives(arg, flag) === '' ? args[i + 1] : gives(arg, flag))?.split('=')[0]!.trim()
        return !!key && !key.startsWith('-') && options.includes(key)
      }),
  )
}

/** What sets a session's model or effort already, so that none is to pick: the daemon's `launch.args`, or the extra
 *  arguments typed here. A session without a terminal takes neither. */
export function setBy(what: 'model' | 'effort', runtime: RuntimeInfo | undefined, extra: string, headless: boolean): string | null {
  if (!runtime || headless) return null
  if (runtime.args_set?.includes(what)) return 'launch.args'
  return setsOption(splitArgs(extra), what === 'model' ? runtime.model_options : runtime.effort_options) ? 'the extra arguments' : null
}
