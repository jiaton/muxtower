/** Runs a screen's command against the hub; returns the footer line that reports it. */
import { HubError, unwrap, type HubClient } from '@/hub/client'
import type { Session } from '@/hub/types'
import type { Command } from '@/state/model'

export interface CommandEffects {
  sessions(list: Session[]): void
  reconnect(): void
  exit(): Promise<void>
  rejected(): void
}

export async function runCommand(client: HubClient, command: Command, effects: CommandEffects): Promise<string | null> {
  try {
    switch (command.type) {
      case 'approve': {
        const params = { path: { session_id: command.id } }
        const result = unwrap(
          await client.POST('/v1/sessions/{session_id}/approve', { params, body: { option: command.option, ...expecting(command) } }),
        )
        return result.option === 'deny' ? 'Denied' : 'Sent'
      }
      case 'answer': {
        const params = { path: { session_id: command.id } }
        unwrap(
          await client.POST('/v1/sessions/{session_id}/approve', { params, body: { answers: command.answers, ...expecting(command) } }),
        )
        return 'Sent'
      }
      case 'deny':
        unwrap(
          await client.POST('/v1/sessions/{session_id}/deny', { params: { path: { session_id: command.id } }, body: expecting(command) }),
        )
        return 'Denied'
      case 'input': {
        const body = { text: command.text ?? null, key: command.key ?? null, enter: command.text !== undefined }
        const result = await client.POST('/v1/sessions/{session_id}/input', { params: { path: { session_id: command.id } }, body })
        unwrap(result)
        return result.response.status === 202 ? 'Message held' : command.key ? 'Interrupted' : 'Sent'
      }
      case 'refresh':
        effects.sessions(unwrap(await client.GET('/v1/sessions')))
        effects.reconnect()
        return 'Up to date'
      case 'exit':
        await effects.exit()
        return null
    }
  } catch (error) {
    if (error instanceof HubError && error.tokenRejected) effects.rejected()
    if (error instanceof HubError && error.requestChanged && command.type in NOT_DONE) return changed(client, command, effects)
    return error instanceof Error ? error.message : 'Something went wrong'
  }
}

const expecting = ({ expected }: { expected?: string }) => (expected ? { expected } : {})

const NOT_DONE: Partial<Record<Command['type'], string>> = {
  approve: 'Nothing was approved.',
  answer: 'Nothing was sent.',
  deny: 'Nothing was declined.',
}

/** The request an answer was for is not the one waiting: the list is read anew, so that what waits now is on screen, and
 *  the footer says what happened, in the app's words. */
async function changed(client: HubClient, command: Command, effects: CommandEffects): Promise<string> {
  const said = `The request changed. ${NOT_DONE[command.type]}`
  const { data: list } = await client.GET('/v1/sessions').catch(() => ({ data: undefined }))
  if (!list) return said
  effects.sessions(list)
  const session = 'id' in command && list.find((s) => s.id === command.id)
  if (!session || !session.needs_attention || !session.pending || session.state === 'error') return 'Already answered. Nothing was sent.'
  const isNew = 'expected' in command && session.pending.request_id !== command.expected
  return isNew ? `${said} This is the new one.` : said
}
