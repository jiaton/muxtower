import { useEffect, useRef } from 'react'
import { useMutation, useMutationState, useQueryClient } from '@tanstack/react-query'
import { unwrap } from '@/lib/api/client'
import { useDaemonClient } from '@/lib/daemons/use-daemon-client'
import { daemonKey } from '@/lib/query'
import { samePrompt, type Asked } from '../model/prompt-id'

/** Every answer to a session's prompt (a choice, a form's answers, a no) is a mutation under this key, wherever it was
 *  pressed: what is under way, and how the last one ended, are read from there (`useAnswerState`), so a view switched, a
 *  prompt drawn anew or its options gone for a moment never lose it. Its context is the prompt it answers. */
const answerKey = (daemonId: string, sessionId: string) => [...daemonKey(daemonId, 'answer'), sessionId]
const answering = (daemonId: string, sessionId: string, prompt?: Asked | null) => ({
  mutationKey: answerKey(daemonId, sessionId),
  onMutate: () => prompt ?? null,
})

/** Where the answer to `prompt`, the session's now, stands. `under`: one is on its way to the session, whatever it
 *  answers; `isUnder` says it at this very moment, before the page has drawn it. `went`: this prompt's was taken.
 *  `error`: why this prompt's last one was refused. Forgotten with the prompt: the same words asked again are another. */
export function useAnswerState(daemonId: string, sessionId: string, prompt: Asked | null) {
  const queryClient = useQueryClient()
  const mutationKey = answerKey(daemonId, sessionId)
  const all = useMutationState({
    filters: { mutationKey },
    select: (m) => ({ status: m.state.status, error: m.state.error, asked: m.state.context as Asked | null | undefined }),
  })
  const shown = useRef(prompt)
  useEffect(() => {
    // Another prompt than the one before it, though it may say the same as one answered before that one had its id.
    const another = !samePrompt(shown.current, prompt)
    shown.current = prompt
    const cache = queryClient.getMutationCache()
    for (const m of cache.findAll({ mutationKey: answerKey(daemonId, sessionId) }))
      if (m.state.status !== 'pending' && (another || !samePrompt(m.state.context as Asked | null, prompt))) cache.remove(m)
  }, [queryClient, daemonId, sessionId, prompt, all])
  const last = all.filter((m) => samePrompt(m.asked, prompt)).at(-1)
  return {
    under: all.some((m) => m.status === 'pending'),
    isUnder: () => queryClient.isMutating({ mutationKey }) > 0,
    went: last?.status === 'success',
    error: last?.status === 'error' ? last.error : null,
  }
}

/** `prompt`: the one the owner sees; with a `request_id`, answered only while it still waits (else 409). */
export function useApprove(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    ...answering(daemonId, sessionId, prompt),
    mutationFn: async (option?: string) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: option ?? null, expected: prompt?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** An answer to a multiple-choice prompt: the labels picked for each question, in order, and the owner's own words
 *  for those answered so (`typed`, null for the others; none at all: not sent, as an older daemon knows it not). */
export interface Answer {
  answers: string[][]
  typed?: (string | null)[]
}

/** Answers every question of a multiple-choice prompt at once. */
export function useAnswer(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    ...answering(daemonId, sessionId, prompt),
    mutationFn: async ({ answers, typed }: Answer) =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/approve', {
          params: { path: { session_id: sessionId } },
          body: { option: null, answers, ...(typed ? { typed } : {}), expected: prompt?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

export function useDeny(daemonId: string, sessionId: string, prompt?: Asked | null) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    ...answering(daemonId, sessionId, prompt),
    mutationFn: async () =>
      unwrap(
        await client!.POST('/v1/sessions/{session_id}/deny', {
          params: { path: { session_id: sessionId } },
          body: { expected: prompt?.request_id ?? null },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}

/** Try again on a session whose last turn failed: the first thing held for it goes. `held` false: nothing is. */
export function useRetry(daemonId: string, sessionId: string) {
  const client = useDaemonClient(daemonId)
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await client!.POST('/v1/sessions/{session_id}/retry', { params: { path: { session_id: sessionId } } })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: daemonKey(daemonId, 'sessions') }),
  })
}
