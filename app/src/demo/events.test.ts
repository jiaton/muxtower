import { afterEach, expect, it, vi } from 'vitest'
import type { Trigger } from '@/lib/api/types'

afterEach(() => vi.unstubAllGlobals())

it('asked for, one that names a session gone past its first three: counted with the others, and among all of them', async () => {
  vi.stubGlobal('location', new URL('https://app.example/?events=states'))
  vi.resetModules()
  const [{ respond }, { World }, { DEMO_DAEMON }, { scenes }] = await Promise.all([
    import('./server'),
    import('./world'),
    import('./scenes/session'),
    import('./scenes'),
  ])
  const world = new World(scenes(), () => {})
  const get = async (path: string) => (await respond(world, new Request(`${DEMO_DAEMON.url}/v1/triggers${path}`))).json()
  const note = ((await get('')) as Trigger[]).find((t) => t.name === 'note-it')!
  const all = (await get(`/${note.id}/watched`)) as { name: string; gone: boolean }[]
  expect([note.watched!.count, note.watched!.first.map((s) => s.gone)]).toEqual([5, [false, false, false]])
  expect(all.map((s) => s.gone)).toEqual([false, false, false, false, true])
  expect(all.slice(0, 3).map((s) => s.name)).toEqual(note.watched!.first.map((s) => s.name))
})
