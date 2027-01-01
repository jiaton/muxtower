import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import { WithTriggers } from '@/features/triggers/test/follow'
import { fakeHub, session } from '@/features/triggers/test/hub'
import { outside, timer } from '@/features/triggers/test/timers'
import { useDaemonsStore } from '@/lib/daemons/store'
import { answered, testClient, wrapper } from '@/test/render'
import { ShowPanes } from './-panes'

beforeEach(() => useDaemonsStore.setState({ daemons: [] }))

/** What the button says, in the list's header (`list: false`) and in a session's. */
async function says(words: string, hub: Parameters<typeof fakeHub>[1], list: boolean) {
  fakeHub('box', hub)
  const client = testClient()
  const Wrapper = wrapper(client)
  render(
    <Wrapper>
      <WithTriggers>
        <ShowPanes list={list} daemons={false} />
      </WithTriggers>
    </Wrapper>,
  )
  await answered(client)
  await waitFor(() => expect(screen.getByRole('button')).toHaveAccessibleName(words))
}

const FAILING = timer('nightly', { enabled: false, paused_by: 'failures', needs_owner: 'failures' })
const WAITING = outside('watch-reviews', {
  approval: { state: 'pending' },
  needs_owner: 'approval',
  origin: { kind: 'agent', session_id: 'maker', concierge: false },
})
const asking = session('maker', { needs_you: true, trigger_approvals: [{ id: WAITING.id, name: WAITING.name, instruction: null }] })

it('the list’s button counts a trigger paused by failures, and one waiting through the session that made it, once', () =>
  says('Show the sidebar (2 need you)', { sessions: [session('builder'), asking], triggers: [FAILING, WAITING, timer('ci')] }, false))

it('a session’s button: one waiting whose maker is not listed counts by itself', () =>
  says('Show sessions (1 needs you)', { sessions: [session('builder')], triggers: [WAITING] }, true))

it('a hub from before timers: its sessions alone, as before', () =>
  says('Show the sidebar (1 needs you)', { sessions: [asking], triggers: [WAITING], timers: false }, false))
