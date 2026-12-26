import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { optionalImport } from './optional-import'

beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  delete window.optionalImports
})

it('gives what loads; a failure is null, its very error kept a moment for the recovery script', async () => {
  expect(await optionalImport(async () => 'code')).toBe('code')
  const error = new Error('Importing a module script failed.')
  expect(await optionalImport(() => Promise.reject(error))).toBeNull()
  expect([...window.optionalImports!].map((p) => p.error)).toEqual([undefined, error])
  vi.runAllTimers()
  expect(window.optionalImports!.size).toBe(0)
})
