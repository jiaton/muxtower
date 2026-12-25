import type { PendingAction } from '@/lib/api/types'

/** What tells a prompt from another: its request's id, else what it says. */
export type Asked = Partial<Pick<PendingAction, 'request_id' | 'kind' | 'tool_name' | 'detail'>>

const said = (p: Asked) => `${p.kind ?? ''}:${p.tool_name ?? ''}:${p.detail ?? ''}`

export const promptIdOf = (prompt: Asked) => prompt.request_id ?? said(prompt)

/** Whether both are one prompt: by their ids, or by what they say where one has none (it can get its id a moment later). */
export const samePrompt = (a: Asked | null | undefined, b: Asked | null | undefined) =>
  !!a && !!b && (a.request_id && b.request_id ? a.request_id === b.request_id : said(a) === said(b))
