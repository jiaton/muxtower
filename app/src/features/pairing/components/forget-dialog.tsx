import { useMutation, useQuery } from '@tanstack/react-query'
import { RotateCw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { TextLink } from '@/components/ui/text-link'
import { dropPush } from '@/features/push/api/use-push'
import { check, createDaemonClient } from '@/lib/api/client'
import { finishForget, startEnding, stopEnding } from '@/lib/daemons/store'
import type { Daemon } from '@/lib/daemons/types'
import { LOCKED_OUT } from '@/lib/docs'
import { daemonKey } from '@/lib/query'
import { isPresetToken, useRuntimeConfig } from '@/lib/runtime-config'
import { endAccess, readStanding, type EndedAccess } from '../api/end-access'

/** The warning about the last device comes up by itself, under a finger already on its way: a press counts as an answer to
 *  it only once it has stood this long. */
const SEEN_MS = 1_000
const PUSH_MS = 1_000 // this browser's own push: done at once, or left to the browser

const atMost = (ms: number, work: Promise<unknown>) =>
  Promise.race([work.catch(() => undefined), new Promise((resolve) => setTimeout(resolve, ms))])

/** The token is not this device's to end: what it is pushed there is. */
async function endPushThere({ url, token, pushSubscriptionId }: Daemon) {
  if (!pushSubscriptionId) return
  const path = { subscription_id: pushSubscriptionId }
  check(await createDaemonClient({ url, token }).DELETE('/v1/push/subscriptions/{subscription_id}', { params: { path } }))
}

/**
 * Forget a daemon on this device: ends this device's access there (`endAccess`), then drops its push in this browser and
 * the pairing. Never refused: with no answer, it can be forgotten here alone. A token that is not this device's own (the
 * shared one, the site's) stays. While the end is asked for, a refusal of the token is that end (`startEnding`): then the
 * pairing goes, in whichever window hears it, and this dialog with it. It follows the pairing: refused, there is nothing
 * to end.
 */
export function ForgetDialog({ daemon, onClose }: { daemon: Daemon; onClose: () => void }) {
  const { id, name, token } = daemon
  const preset = isPresetToken(daemon, useRuntimeConfig().data)
  const paired = !!token && !daemon.rejected
  const asked = useQuery({
    queryKey: daemonKey(id, 'standing'),
    enabled: paired && !preset,
    queryFn: () => readStanding(daemon),
    gcTime: 0,
    staleTime: Infinity,
    refetchOnReconnect: false,
  })
  const standing = asked.data
  // What the last press found, kept while the next one runs, but for "did not answer", which that one may change.
  const [told, setTold] = useState<EndedAccess>()
  const forget = useMutation({
    onMutate: ({ ends }) => setTold((before) => (ends && before?.state === 'silent' ? undefined : before)),
    onSuccess: setTold,
    mutationFn: async (how: { ends: boolean; lastSeen?: boolean }) => {
      if (how.ends) {
        const result = await endAccess(daemon, { lastSeen: how.lastSeen, before: () => startEnding(id, token!) })
        if (result.state !== 'ended') return result
      } else if (preset || shared) await atMost(PUSH_MS * 2, endPushThere(daemon))
      await atMost(PUSH_MS, dropPush(id, token))
      finishForget(id, token)
      onClose() // paired anew meanwhile, it is still listed
      return { state: 'ended' as const }
    },
  })
  const shared = !!standing?.shared || told?.state === 'shared'
  const own = paired && !standing?.refused && !preset && !shared
  const silent = own && told?.state === 'silent'
  const last = own && !silent && (!!standing?.last || told?.state === 'last')
  const device = (told && 'name' in told ? told.name : undefined) ?? standing?.name

  const words = () => {
    if (!paired || standing?.refused) return `This device has no access to ${name}. This only removes it from the list.`
    if (preset) return `The site you opened adds ${name} by itself. It comes back when you reload.`
    if (shared) return `All devices use the same token for ${name}. This only removes it from this device; the token stays valid.`
    if (silent)
      return `${name} did not answer, so this device may still have access there. Try again, or forget it here and revoke ${device ? `“${device}”` : 'this device'} from another paired device.`
    return (
      <>
        This device loses its access to {name}. Pairing again needs a new code.{' '}
        {last ? (
          <span className="mt-2 block">
            No other device is listed there. Without one, {name} has to be unlocked at that computer before a device can pair again:{' '}
            <TextLink href={LOCKED_OUT} target="_blank" rel="noreferrer noopener">
              Locked out
            </TextLink>
            .
          </span>
        ) : null}
      </>
    )
  }
  const action = () => {
    if (own && forget.isPending && forget.variables?.ends) return 'Ending access…'
    if (silent)
      return (
        <>
          <RotateCw /> Try again
        </>
      )
    return (
      <>
        <Trash2 /> {last ? 'Forget all the same' : 'Forget'}
      </>
    )
  }
  return (
    <ConfirmDialog
      weight={last ? 'destructive' : 'normal'}
      title={`Forget ${name} on this device?`}
      description={words()}
      action={action()}
      other={silent ? { label: 'Forget anyway', onPress: () => forget.mutate({ ends: false }) } : undefined}
      held
      apart={last && told?.state === 'last'}
      progress={{ isPending: forget.isPending, error: forget.error }}
      onConfirm={() => {
        const seen = told?.state === 'last' || Date.now() - asked.dataUpdatedAt >= SEEN_MS
        if (last && !seen) setTold({ state: 'last', name: device })
        else forget.mutate({ ends: own, lastSeen: last })
      }}
      onCancel={() => {
        stopEnding(id)
        onClose()
      }}
    />
  )
}
