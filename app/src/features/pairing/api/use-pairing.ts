import { useMutation } from '@tanstack/react-query'
import { ApiError, createDaemonClient, unwrap } from '@/lib/api/client'
import { codesLimited, issuedCode } from '@/lib/api/pair-code'
import { pairingAt, useDaemonsStore, usePairedDaemons } from '@/lib/daemons/store'
import { pairAddress } from '@/lib/reach'
import type { PairTarget } from '../pair-link'
import { endOlder, leavesOne } from './end-older'

export interface ClaimOutcome {
  ok: boolean
  message: string
}

/** Redeems one-time codes and adds each daemon with its own new device token: one outcome per target. */
export function claimTargets(targets: PairTarget[], deviceName: string): Promise<ClaimOutcome[]> {
  return Promise.all(
    targets.map(async (target): Promise<ClaimOutcome> => {
      const { url, problem } = pairAddress(target.url, location)
      if (problem || !target.code.trim()) return { ok: false, message: problem ?? 'Enter a pairing code.' }
      try {
        const client = createDaemonClient({ url, token: null })
        const result = unwrap(
          await client.POST('/v1/pair/claim', { redirect: 'error', body: { code: target.code, device_name: deviceName } }),
        )
        if (typeof result?.token !== 'string' || !result.token || typeof result.daemon_name !== 'string')
          return { ok: false, message: 'Unexpected response. Check the daemon address.' }
        const { token } = result
        const before = pairingAt(url)
        const at = Date.now()
        const older = leavesOne(before, token) ? { older: [...(before?.older ?? []), { at }] } : {}
        const name = target.name || result.daemon_name
        useDaemonsStore.getState().add({ name, followName: !target.name, url, token, preset: false, ...older })
        if (before) void endOlder(before, token, at).catch(() => undefined) // what is left is noted
        return { ok: true, message: 'Paired' }
      } catch (error) {
        // The response or a proxy error may echo the request, including the code.
        if (error instanceof ApiError) {
          if (error.blockedByGate) return { ok: false, message: 'Check access to the daemon, then retry.' }
          if (error.status === 401) return { ok: false, message: 'Code incorrect, used or expired. Enter a new code.' }
          if (error.status === 429) return { ok: false, message: 'Too many attempts. Wait a minute before retrying.' }
          if (error.status === 400 && error.message.startsWith('a device name '))
            return { ok: false, message: 'This device name is not allowed. Choose another, then retry.' }
          return { ok: false, message: `Pairing failed (HTTP ${error.status}). Check the address and code.` }
        }
        return { ok: false, message: 'Cannot reach the daemon. Check its address, port and network access.' }
      }
    }),
  )
}

/** Redeems one-time codes and adds each daemon with its own new device token. */
export function useClaim() {
  return useMutation({
    mutationFn: ({ targets, deviceName }: { targets: PairTarget[]; deviceName: string }) => claimTargets(targets, deviceName),
  })
}

/** Fresh one-time codes for every paired daemon, to hand to another device; `limited`: those that give none for now
 *  (too many asked for), each with its wait. */
export function useShareCodes() {
  const daemons = usePairedDaemons()
  return useMutation({
    mutationFn: async () => {
      const own = daemons.filter((d) => !d.via)
      const results = await Promise.allSettled(
        own.map(async (d) => {
          const code = issuedCode(unwrap(await createDaemonClient(d).POST('/v1/pair/codes')))
          return { url: d.url, code: code.code, name: d.name, expiresAt: code.expires_at }
        }),
      )
      const codes = results.flatMap((r) => (r.status === 'fulfilled' ? [r.value] : []))
      const limited = results.flatMap((r, i) => {
        const why = r.status === 'rejected' ? codesLimited(r.reason) : null
        return why ? [`${own[i]!.name}: ${why}`] : []
      })
      return { codes, limited }
    },
  })
}
