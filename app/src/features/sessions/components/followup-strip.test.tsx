import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { describe, expect, it } from 'vitest'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { FollowupStrip } from './followup-strip'

describe('FollowupStrip', () => {
  it('shows pending follow-up countdown and wires Run now and Cancel buttons', async () => {
    const daemon = addDaemon()
    const calls: string[] = []
    server.use(
      http.post(`${DAEMON_URL}/v1/followups/:id/run`, ({ params }) => {
        calls.push(`run:${params.id}`)
        return HttpResponse.json({ id: params.id, status: 'done' })
      }),
      http.delete(`${DAEMON_URL}/v1/followups/:id`, ({ params }) => {
        calls.push(`cancel:${params.id}`)
        return HttpResponse.json({ id: params.id, status: 'cancelled' })
      }),
    )

    const nextRun = new Date(Date.now() + 5 * 60_000).toISOString()
    render(
      <FollowupStrip
        daemonId={daemon.id}
        followups={[
          {
            id: 'fu_abc123',
            instruction: 'Check Dry Run status',
            delay_seconds: 300,
            next_run_at: nextRun,
            runs_done: 1,
            max_runs: 6,
            repeat: true,
          },
        ]}
      />,
      { wrapper: wrapper() },
    )

    expect(screen.getByText(/Follow-up in 5m \(2\/6\)/)).toBeInTheDocument()
    expect(screen.getByText('Check Dry Run status')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Run now/i }))
    await waitFor(() => expect(calls).toContain('run:fu_abc123'))

    fireEvent.click(screen.getByRole('button', { name: /Cancel/i }))
    await waitFor(() => expect(calls).toContain('cancel:fu_abc123'))
  })
})
