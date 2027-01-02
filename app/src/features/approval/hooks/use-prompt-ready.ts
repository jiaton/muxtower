import { useEffect, useState } from 'react'
import { PROMPT_ARM_MS } from '@/lib/shortcuts'
import { samePrompt, type Asked } from '../model/prompt-id'

interface Seen {
  session: string
  prompt: Asked | null
  ready: boolean
}

const same = (a: Asked | null, b: Asked | null) => a === b || (!a && !b) || samePrompt(a, b)

/**
 * False for the first `PROMPT_ARM_MS` of a request that takes another's place in a session: a second tap meant for the
 * last one lands on its buttons, so they take nothing yet and look so. Not for one that comes where none was. For what
 * stays drawn from one request to the next.
 */
export function usePromptReady(session: string, prompt: Asked | null): boolean {
  const [seen, setSeen] = useState<Seen>({ session, prompt, ready: true })
  let now = seen
  if (seen.session !== session || !same(seen.prompt, prompt))
    now = { session, prompt, ready: seen.session !== session || !seen.prompt || !prompt }
  else if (seen.prompt?.request_id !== prompt?.request_id) now = { ...seen, prompt } // its id came a moment later
  if (now !== seen) setSeen(now) // while rendering: its buttons never show ready, not for a frame
  useEffect(() => {
    if (seen.ready) return
    const timer = setTimeout(() => setSeen((s) => (s === seen ? { ...s, ready: true } : s)), PROMPT_ARM_MS)
    return () => clearTimeout(timer)
  }, [seen])
  return now.ready
}
