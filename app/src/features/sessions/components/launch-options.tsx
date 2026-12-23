import { useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { Banner } from '@/components/ui/banner'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import type { RuntimeInfo } from '@/lib/api/types'
import { AGENTS_OWN, setBy } from '../model/launch'
import { Label } from '@/components/ui/label'
import { ink } from '@/components/ui/intents'

const CUSTOM_MODEL = '__custom__'

/** How a new session starts: its permission mode (the runtime's own list; by default what the daemon is set
 *  to, else the agent's own settings) and, under Advanced, model, reasoning effort (the agent's default
 *  first; the ones picked last shown picked, and named beside "Advanced"; none to pick
 *  where arguments set it already) and extra arguments. Warns of a mode that asks nothing or has no sandbox. */
export function LaunchOptions({
  runtime,
  headless = false,
  mode,
  onMode,
  model = null,
  onModel,
  effort = null,
  onEffort,
  extra,
  onExtra,
}: {
  runtime: RuntimeInfo | undefined
  headless?: boolean
  mode: string | null
  onMode: (mode: string | null) => void
  model?: string | null
  onModel?: (model: string | null) => void
  effort?: string | null
  onEffort?: (effort: string | null) => void
  extra: string
  onExtra: (extra: string) => void
}) {
  const [customModel, setCustomModel] = useState(false)
  const modes = headless ? [] : (runtime?.permission_modes ?? [])
  const fallback = runtime?.default_mode ?? AGENTS_OWN
  const shown = mode ?? fallback
  const dangerous = modes.find((m) => m.id === shown)?.dangerous
  const label = (id: string) =>
    id === AGENTS_OWN ? "Agent's default (from its own settings)" : (modes.find((m) => m.id === id)?.label ?? id)

  const supportsModel = Boolean(runtime?.supports_model && onModel)
  const models = runtime?.models ?? []
  const modelBy = setBy('model', runtime, extra, headless)
  const shownModel = modelBy ? '' : (model ?? runtime?.default_model ?? '')
  const typedModel = (!modelBy && customModel) || (shownModel !== '' && !models.some((m) => m.id === shownModel))

  const efforts = onEffort ? (runtime?.effort_levels ?? []) : []
  const effortBy = setBy('effort', runtime, extra, headless)
  const shownEffort = effortBy ? '' : (effort ?? runtime?.default_effort ?? '')
  const picks = [
    supportsModel ? (models.find((m) => m.id === shownModel)?.label ?? shownModel) : '',
    efforts.find((e) => e.id === shownEffort)?.label ?? '',
  ].filter(Boolean)
  const showAdvanced = !headless || supportsModel || efforts.length > 0

  return (
    <>
      {modes.length ? (
        <Label>
          Permission mode
          <Select value={shown} onChange={(e) => onMode(e.target.value === fallback ? null : e.target.value)} aria-label="Permission mode">
            <option value={AGENTS_OWN}>{label(AGENTS_OWN)}</option>
            {modes.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
                {m.id === fallback ? ' (this daemon’s default)' : ''}
              </option>
            ))}
          </Select>
        </Label>
      ) : null}
      {dangerous ? (
        <Banner tone="warning">
          <TriangleAlert />
          <span>
            {label(shown)}: it runs commands without asking you. Only where a mistake costs nothing (a container, a throwaway checkout).
          </span>
        </Banner>
      ) : null}
      {showAdvanced ? (
        <details className={ink.body}>
          <summary className={ink.quiet}>{['Advanced', ...picks].join(' · ')}</summary>
          <div className="mt-2 flex flex-col gap-3">
            {supportsModel || efforts.length ? (
              <div className={supportsModel && efforts.length ? 'grid grid-cols-1 gap-3 sm:grid-cols-2' : 'flex flex-col gap-3'}>
                {supportsModel ? (
                  <div className="flex flex-col gap-1.5">
                    <Label>
                      Model
                      <Select
                        disabled={!!modelBy}
                        value={typedModel ? CUSTOM_MODEL : shownModel}
                        onChange={(e) => {
                          const custom = e.target.value === CUSTOM_MODEL
                          setCustomModel(custom)
                          onModel?.(custom ? '' : e.target.value)
                        }}
                        aria-label="Model"
                      >
                        <option value="">{modelBy ? `Set by ${modelBy}` : 'Agent’s default'}</option>
                        {models.map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.label}
                          </option>
                        ))}
                        <option value={CUSTOM_MODEL}>Custom…</option>
                      </Select>
                    </Label>
                    {typedModel ? (
                      <Input
                        value={shownModel}
                        onChange={(e) => {
                          setCustomModel(true) // emptied, it is still being typed
                          onModel?.(e.target.value)
                        }}
                        placeholder="Model ID or alias"
                        aria-label="Custom model"
                        className={ink.code}
                        spellCheck={false}
                        autoCapitalize="off"
                      />
                    ) : null}
                  </div>
                ) : null}
                {efforts.length ? (
                  <Label>
                    Effort
                    <Select disabled={!!effortBy} value={shownEffort} onChange={(e) => onEffort?.(e.target.value)} aria-label="Effort">
                      <option value="">{effortBy ? `Set by ${effortBy}` : 'Agent’s default'}</option>
                      {efforts.map((level) => (
                        <option key={level.id} value={level.id}>
                          {level.label}
                        </option>
                      ))}
                    </Select>
                  </Label>
                ) : null}
              </div>
            ) : null}
            {headless ? null : (
              <label className={`${ink.strong} flex flex-col gap-1.5`}>
                Extra arguments <span className={ink.aside}>for {runtime?.binary ?? 'the agent'}, after the daemon&apos;s defaults</span>
                <Input
                  value={extra}
                  onChange={(e) => onExtra(e.target.value)}
                  placeholder="--add-dir ../docs"
                  className={ink.code}
                  spellCheck={false}
                  autoCapitalize="off"
                />
              </label>
            )}
          </div>
        </details>
      ) : null}
    </>
  )
}
