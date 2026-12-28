import { Plus } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { createDaemonClient } from '@/lib/api/client'
import { useDaemonMe } from '@/features/daemons/api/use-daemon-me'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogTrigger } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { usePairedDaemons } from '@/lib/daemons/store'
import { expandHome } from '@/lib/folder-paths'
import { useNodes } from '@/lib/daemons/use-nodes'
import { useChipGroupsState } from '../api/use-chip-groups'
import { useCreateSession, useRuntimes } from '../api/use-session-mutations'
import { useOpenSession } from '../hooks/use-open-session'
import { entryKey, type SessionEntry } from '../model/facets'
import { useNewSessionPrefs } from '../store'
import { AgentMark } from './agent-mark'
import { NewSessionDirectory, useNewSessionDirectory } from './new-session-directory'
import { said, setBy, splitArgs } from '../model/launch'
import { SessionLaunchError } from './session-launch-error'
import { MissingFolder, isFolderMissing } from './missing-folder'
import { LaunchOptions } from './launch-options'
import { FirstMessage, useFirstPictures } from './first-message'
import { Label } from '@/components/ui/label'
import { chip } from '@/components/ui/chip'
import { ink } from '@/components/ui/intents'
import type { ImageInput } from '@/lib/api/types'
import type { NewSessionPreset } from '../model/new-here'
export type { NewSessionPreset }

/** The new session is given to `useOpenSession`: it is in no list yet. */
const NO_ENTRIES: SessionEntry[] = []

/** Starts a session on a daemon or its node, optionally prefilled from a folder, session or project. */
export function NewSessionDialog({
  trigger,
  preset,
  open: shown,
  onOpenChange,
}: {
  trigger?: ReactNode
  preset?: NewSessionPreset
  open?: boolean
  onOpenChange?: (open: boolean) => void
}) {
  const daemons = usePairedDaemons()
  const [opened, setOpened] = useState(false)
  const open = shown ?? opened
  const setOpen = (value: boolean) => {
    if (!value) {
      setMode(null)
      setModel(null)
      setEffort(null)
      setUnread(null)
      if (create.isError) create.reset() // not one still starting: it is yet to join its project and open
    }
    if (onOpenChange) onOpenChange(value)
    else setOpened(value)
  }
  const [daemonId, setDaemonId] = useState<string>(preset?.daemonId ?? '')
  const [nodeName, setNodeName] = useState<string | null>(preset?.node ?? null)
  const [role, setRole] = useState('')
  const [launchDaemonId, setLaunchDaemonId] = useState<string>()
  const current = daemons.find((d) => d.id === daemonId) ?? daemons[0]
  const nodes = (useNodes(current?.id ?? '', open && !!current).data ?? []).filter((n) => n.online)
  const node = nodes.find((n) => n.name === nodeName) ?? null
  const here = useRuntimes(current?.id ?? '', open && !!current)
  const runtimes = node ? { data: node.runtimes } : here
  const create = useCreateSession(current?.id ?? '')
  const { groups, known } = useChipGroupsState()
  const openSession = useOpenSession(NO_ENTRIES, known ? groups : null)
  const lastRuntime = useNewSessionPrefs((s) => s.runtime)
  const rememberRuntime = useNewSessionPrefs((s) => s.setRuntime)
  const [picked, setRuntime] = useState<string | null>(null)
  // the agent picked here, else the one asked for, else the one started last, as long as this computer has it
  const available = (runtimes.data ?? []).filter((r) => r.available).map((r) => r.name)
  const wanted = preset?.runtime && (available.includes(preset.runtime) || !available.length) ? preset.runtime : lastRuntime
  const runtime = picked ?? (available.includes(wanted) || !available.length ? wanted : available[0])
  const [name, setName] = useState('')
  const [prompt, setPrompt] = useState('')
  const [pickedAccount, setAccountId] = useState<string | null>() // undefined: not chosen here yet
  const [headless, setHeadless] = useState(preset?.headless ?? false)
  const [mode, setMode] = useState<string | null>(null)
  const [model, setModel] = useState<string | null>(null)
  const [effort, setEffort] = useState<string | null>(null)
  const [extra, setExtra] = useState('')
  const info = runtimes.data?.find((r) => r.name === runtime)
  const canRunHeadless = Boolean(info?.headless)
  const asHeadless = headless && canRunHeadless
  const pictures = useFirstPictures()
  const [reading, setReading] = useState(false) // the pictures, for the request
  const [unread, setUnread] = useState<string | null>(null)
  const takesPictures = Boolean(asHeadless ? info?.first_images_headless : info?.first_images)
  // The text never goes without its pictures: not while one is being made small, nor to an agent that takes none.
  const picturesWait = pictures.pending > 0 || (pictures.items.length > 0 && !takesPictures)
  const me = useDaemonMe(current?.id ?? '')
  const accounts = asHeadless ? [] : ((nodeName ? node?.accounts : me.data?.accounts) ?? []).filter((a) => a.runtime === runtime)
  const asked = pickedAccount === undefined ? preset?.account : undefined
  const accountId = pickedAccount ?? accounts.find((a) => a.id === asked || a.label === asked)?.id ?? null
  // Never started as Default only because the accounts are not known yet.
  const accountWaits = Boolean(asked) && !asHeadless && !nodeName && me.isPending
  const accountUnavailable = accountId !== null && !accounts.some((account) => account.id === accountId)
  // The machine's default folder: shown in the empty field, and where it starts if left empty.
  const home = (nodeName ? node?.home_folder : me.data?.home_folder) ?? null
  const fallback = nodeName ? node?.default_folder : me.data?.default_folder
  const directory = useNewSessionDirectory(preset?.cwd ?? '', home)
  const places = current?.id === preset?.daemonId && nodeName === preset?.node ? preset?.places : undefined
  const changeComputer = (name: string | null) => {
    directory.setCwd(directory.cwd)
    setNodeName(name)
    setAccountId(null)
    setMode(null)
    setModel(null)
    setEffort(null)
  }

  if (!current) return null
  const computer = nodeName ? (node?.label ?? nodeName) : "the daemon's machine"

  // Start and "Create and start" alike.
  const cannotStart = create.isPending || reading || picturesWait || accountUnavailable || accountWaits || (!!nodeName && !node)

  // Refused as its folder is missing: asked about while the form still names that folder on that computer.
  const refused = create.variables
  const folderMissing = create.isError && isFolderMissing(create.error)
  const asksToCreate =
    folderMissing &&
    launchDaemonId === current.id &&
    (refused?.node ?? null) === nodeName &&
    (refused?.cwd ?? null) === (directory.cwd.trim() || null)

  /** `createCwd`: only from the owner's "Create and start", never from Start. */
  const start = async (createCwd = false) => {
    if (cannotStart) return
    setUnread(null)
    let images: ImageInput[] | undefined = []
    if (pictures.items.length) {
      setReading(true)
      try {
        images = await pictures.encode()
      } catch {
        setUnread('Could not read a picture: remove it and add it again.')
        return
      } finally {
        setReading(false)
      }
      if (!images) return // the dialog went meanwhile
    }
    setLaunchDaemonId(current.id)
    const chosenModel = info?.supports_model && !setBy('model', info, extra, asHeadless) ? said(model, info.default_model) : undefined
    const chosenEffort =
      info?.effort_levels?.length && !setBy('effort', info, extra, asHeadless) ? said(effort, info.default_effort) : undefined
    const starting = create.mutateAsync({
      runtime, cwd: directory.cwd.trim() || null, name: name.trim() || null, headless: asHeadless, node: node?.name ?? null,
      ...(accountId ? { account_id: accountId } : {}),
      ...(chosenModel !== undefined ? { model: chosenModel } : {}),
      ...(chosenEffort !== undefined ? { effort: chosenEffort } : {}),
      permission_mode: asHeadless ? null : mode, args: asHeadless ? [] : splitArgs(extra), prompt: prompt.trim() || null,
      ...(images.length ? { images } : {}), // an older daemon refuses a field it does not know
      ...(createCwd ? { create_cwd: true } : {}),
    }) // prettier-ignore
    // Awaited here, not in the mutation's callbacks: those are dropped when another request takes the dialog's place.
    const session = await starting.catch(() => null) // why is shown below (`create.isError`)
    if (!session) return
    let made = session
    // Its project only when it was set; one worked out (git, a folder) the new session works out itself.
    if (preset?.project && (preset.setProject || role.trim())) {
      const body = {
        rename_project: false,
        ...(preset.setProject ? { project: preset.project } : {}),
        ...(role.trim() ? { role: role.trim() } : {}),
      }
      const joined = await createDaemonClient(current).PUT('/v1/sessions/{session_id}/team', {
        params: { path: { session_id: session.id } },
        body,
      })
      made = joined.data ?? made // with its project, which the first answer has not
    }
    rememberRuntime(runtime)
    pictures.clear()
    setOpen(false)
    openSession(current.id, session.id, { key: entryKey(current.id, session.id), daemon: current, session: made })
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      {preset && !trigger ? null : (
        <DialogTrigger asChild>
          {trigger ?? (
            <Button size="sm">
              <Plus /> New session
            </Button>
          )}
        </DialogTrigger>
      )}
      <DialogContent
        title="New session"
        description={
          asHeadless
            ? `Starts an agent without a terminal on ${computer}: talk to it here.`
            : `Starts an agent in a tmux session on ${computer}.`
        }
      >
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            void start()
          }}
        >
          {daemons.length > 1 ? (
            <fieldset className="flex flex-col gap-1.5">
              <legend className={`${ink.label} mb-1.5`}>Daemon</legend>
              <div className="flex flex-wrap gap-2">
                {daemons.map((d) => (
                  <Button
                    key={d.id}
                    variant="plain"
                    aria-pressed={d.id === current?.id}
                    className={chip({ kind: 'choice' })}
                    onClick={() => {
                      setDaemonId(d.id)
                      changeComputer(null)
                    }}
                  >
                    {d.name}
                  </Button>
                ))}
              </div>
            </fieldset>
          ) : null}
          {nodes.length || nodeName ? (
            <fieldset className="flex flex-col gap-1.5">
              <legend className={`${ink.label} mb-1.5`}>Computer</legend>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="plain"
                  aria-pressed={nodeName === null}
                  className={chip({ kind: 'choice' })}
                  onClick={() => changeComputer(null)}
                >
                  {me.data?.machine_label ?? current?.name}
                </Button>
                {nodes.map((n) => (
                  <Button
                    key={n.name}
                    variant="plain"
                    aria-pressed={n.name === node?.name}
                    className={chip({ kind: 'choice' })}
                    onClick={() => changeComputer(n.name)}
                  >
                    {n.label ?? n.name}
                  </Button>
                ))}
              </div>
            </fieldset>
          ) : null}
          <fieldset>
            <legend className={`${ink.label} mb-1.5`}>Agent</legend>
            <div className="flex flex-wrap gap-2">
              {(runtimes.data ?? []).map((r) => (
                <Button
                  key={r.name}
                  variant="plain"
                  aria-pressed={r.name === runtime}
                  disabled={!r.available}
                  title={r.available ? undefined : `${r.binary} is not installed on this daemon`}
                  className={chip({ kind: 'logoChoice' })}
                  onClick={() => {
                    if (r.name !== runtime) {
                      setAccountId(null)
                      setMode(null)
                      setModel(null)
                      setEffort(null)
                    }
                    setRuntime(r.name)
                  }}
                >
                  <AgentMark
                    decorative
                    agent={r.label || r.name}
                    mark={r.icon ? { daemonId: current.id, id: r.icon, runtime: r.name } : null}
                  />
                  {r.label || r.name}
                </Button>
              ))}
            </div>
          </fieldset>
          {canRunHeadless ? (
            <label className={`${ink.label} flex items-center justify-between gap-3`}>
              <span className="flex flex-col">
                Headless
                <span className={ink.aside}>No terminal; its approvals and replies come here</span>
              </span>
              <Switch
                checked={headless}
                onCheckedChange={(value) => {
                  setHeadless(value)
                  setAccountId(null)
                }}
                aria-label="Headless"
              />
            </label>
          ) : null}
          {accounts.length ? (
            <fieldset>
              <legend className={`${ink.label} mb-1.5`}>Account</legend>
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="plain"
                  aria-pressed={accountId === null}
                  className={chip({ kind: 'choice' })}
                  onClick={() => setAccountId(null)}
                >
                  Default
                </Button>
                {accounts.map((account) => (
                  <Button
                    key={account.id}
                    variant="plain"
                    aria-pressed={accountId === account.id}
                    className={chip({ kind: 'choice' })}
                    onClick={() => setAccountId(account.id)}
                  >
                    {account.label}
                  </Button>
                ))}
              </div>
            </fieldset>
          ) : null}
          {accountUnavailable ? (
            <Banner tone="warning">
              The selected account is no longer available.{' '}
              <Button variant="link" size={null} onClick={() => setAccountId(null)}>
                Use Default
              </Button>
            </Banner>
          ) : null}
          <NewSessionDirectory
            directory={directory}
            daemonId={current.id}
            node={nodeName}
            home={home}
            fallback={fallback}
            places={places}
          />
          <Label>
            Name <span className={ink.aside}>optional, defaults to the directory name</span>
            <Input value={name} onChange={(e) => setName(e.target.value)} />
          </Label>
          {preset?.project ? (
            <Label>
              Role in {preset.project} <span className={ink.aside}>optional</span>
              <Input value={role} onChange={(e) => setRole(e.target.value)} placeholder="e.g. reviewer" />
            </Label>
          ) : null}
          <LaunchOptions
            key={`${current.id}:${nodeName ?? ''}:${runtime}`}
            runtime={info}
            headless={asHeadless}
            mode={mode}
            onMode={setMode}
            model={model}
            onModel={setModel}
            effort={effort}
            onEffort={setEffort}
            extra={extra}
            onExtra={setExtra}
          />
          {/* Last: with the place chosen ahead (a preset), only this is left to type; Enter starts it. */}
          <FirstMessage
            text={prompt}
            onText={setPrompt}
            pictures={pictures}
            takes={takesPictures}
            agent={info?.label || runtime}
            autoFocus={!!preset}
          />
          {unread ? <Banner tone="error">{unread}</Banner> : null}
          {asksToCreate ? (
            <MissingFolder
              path={expandHome(refused?.cwd || fallback || '', home)}
              disabled={cannotStart}
              onCreate={() => void start(true)}
              onCancel={() => create.reset()}
            />
          ) : null}
          {create.isError && !folderMissing ? (
            <SessionLaunchError error={create.error} daemonId={launchDaemonId} node={create.variables?.node} />
          ) : null}
          <Button type="submit" disabled={cannotStart}>
            {create.isPending || reading ? 'Starting…' : 'Start'}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  )
}
