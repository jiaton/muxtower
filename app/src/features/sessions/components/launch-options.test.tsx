import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { RuntimeInfo } from '@/lib/api/types'
import { said, setBy, setsOption, splitArgs } from '../model/launch'
import { LaunchOptions } from './launch-options'

const claude = {
  name: 'claude-code', binary: 'claude', available: true, has_hooks: true, headless: false, default_mode: 'agent',
  permission_modes: [
    { id: 'plan', label: 'Plan first', dangerous: false },
    { id: 'bypassPermissions', label: 'Bypass permissions', dangerous: true },
  ],
} as RuntimeInfo // prettier-ignore

describe('how a new session starts', () => {
  it('splits extra arguments as a shell would', () => {
    expect(splitArgs('--model opus --append-system-prompt "be brief"')).toEqual(['--model', 'opus', '--append-system-prompt', 'be brief'])
    expect(splitArgs('  ')).toEqual([])
  })

  it('says a model or effort only when one is shown, or when a remembered one is put back', () => {
    expect(said(null, null)).toBeUndefined()
    expect(said('', null)).toBeUndefined()
    expect(said(null, 'opus')).toBe('opus')
    expect(said(' sonnet ', 'opus')).toBe('sonnet')
    expect(said('', 'opus')).toBe('')
  })

  it('reads arguments that set the model or the effort already, as the daemon does', () => {
    const codex = ['-m', '--model', 'model']
    for (const typed of ['--model o3', '--model=o3', '-m o3', '-mo3', '-c model=o3', '-cmodel=o3', '--config=model=o3'])
      expect(setsOption(splitArgs(typed), codex), typed).toBe(true)
    for (const typed of ['', '--models o3', '-c model_reasoning_effort=low', '-c', 'model=o3'])
      expect(setsOption(splitArgs(typed), codex), typed).toBe(false)
    const runtime = { ...claude, model_options: ['--model'], effort_options: ['--effort'], args_set: ['effort'] } as RuntimeInfo
    expect(setBy('model', runtime, '--model opus', false)).toBe('the extra arguments')
    expect(setBy('effort', runtime, '', false)).toBe('launch.args')
    expect(setBy('effort', runtime, '', true)).toBeNull() // no terminal: it gets neither
    expect(setBy('model', claude, '--model opus', false)).toBeNull() // an older daemon says no options
  })

  it('offers the runtime’s own modes, the agent’s default first, and warns of one that asks nothing', () => {
    let chosen: string | null = null
    const { rerender } = render(<LaunchOptions runtime={claude} mode={null} onMode={(m) => (chosen = m)} extra="" onExtra={() => {}} />)
    const select = screen.getByRole('combobox', { name: 'Permission mode' })
    expect([...select.querySelectorAll('option')].map((o) => o.value)).toEqual(['agent', 'plan', 'bypassPermissions'])
    expect(screen.queryByText(/without asking you/)).toBeNull()
    fireEvent.change(select, { target: { value: 'bypassPermissions' } })
    expect(chosen).toBe('bypassPermissions')
    rerender(<LaunchOptions runtime={claude} mode="bypassPermissions" onMode={() => {}} extra="" onExtra={() => {}} />)
    expect(screen.getByText(/without asking you/)).toBeInTheDocument()
  })

  it('offers the agent’s default first, shows the picks remembered, and names them beside Advanced', () => {
    const withModels = {
      ...claude,
      supports_model: true,
      models: [
        { id: 'opus', label: 'Opus' },
        { id: 'sonnet', label: 'Sonnet' },
      ],
      default_model: 'opus',
      effort_levels: [
        { id: 'low', label: 'Low' },
        { id: 'high', label: 'High' },
      ],
      default_effort: 'high',
    } as RuntimeInfo
    let pickedModel: string | null = null
    let pickedEffort: string | null = null
    render(
      <LaunchOptions
        runtime={withModels}
        mode={null}
        onMode={() => {}}
        model={null}
        onModel={(m) => (pickedModel = m)}
        effort={null}
        onEffort={(e) => (pickedEffort = e)}
        extra=""
        onExtra={() => {}}
      />,
    )
    const advanced = screen.getByText('Advanced · Opus · High').closest('details') // closed, it still says what is sent
    expect(advanced).not.toBeNull()
    const modelSelect = screen.getByRole('combobox', { name: 'Model' })
    const effortSelect = screen.getByRole('combobox', { name: 'Effort' })
    expect(advanced).toContainElement(modelSelect)
    expect(advanced).toContainElement(effortSelect)
    expect(modelSelect).toHaveValue('opus')
    expect(effortSelect).toHaveValue('high')
    expect([...modelSelect.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Agent’s default', 'Opus', 'Sonnet', 'Custom…'])
    expect([...effortSelect.querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Agent’s default', 'Low', 'High'])

    fireEvent.change(modelSelect, { target: { value: '__custom__' } })
    const customInput = screen.getByRole('textbox', { name: 'Custom model' })
    fireEvent.change(customInput, { target: { value: 'claude-opus-5-5' } })
    expect(pickedModel).toBe('claude-opus-5-5')

    fireEvent.change(effortSelect, { target: { value: 'low' } })
    expect(pickedEffort).toBe('low')
    fireEvent.change(effortSelect, { target: { value: '' } })
    expect(pickedEffort).toBe('')
  })

  it('keeps Advanced model and effort visible when headless while hiding permission mode and extra args', () => {
    const codexHeadless = {
      name: 'codex',
      binary: 'codex',
      available: true,
      has_hooks: true,
      headless: true,
      default_mode: 'agent',
      permission_modes: [{ id: 'on-request', label: 'Ask when it wants to', dangerous: false }],
      supports_model: true,
      models: [{ id: 'gpt-5.4', label: 'GPT-5.4' }],
      default_model: 'gpt-5.4',
      effort_levels: [{ id: 'high', label: 'High' }],
      default_effort: 'high',
    } as RuntimeInfo
    render(
      <LaunchOptions
        runtime={codexHeadless}
        headless
        mode={null}
        onMode={() => {}}
        model={null}
        onModel={() => {}}
        effort={null}
        onEffort={() => {}}
        extra=""
        onExtra={() => {}}
      />,
    )
    expect(screen.getByText('Advanced · GPT-5.4 · High')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Model' })).toHaveValue('gpt-5.4')
    expect(screen.getByRole('combobox', { name: 'Effort' })).toHaveValue('high')
    expect(screen.queryByRole('combobox', { name: 'Permission mode' })).toBeNull()
    expect(screen.queryByText(/Extra arguments/)).toBeNull()
  })
})
