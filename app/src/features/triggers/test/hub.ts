import { http, HttpResponse } from 'msw'
import type { RuntimeInfo, Session, StartMode, Trigger, TriggerRun } from '@/lib/api/types'
import { useDaemonsStore } from '@/lib/daemons/store'
import { server } from '@/test/server'

export const session = (id: string, more: Partial<Session> = {}) =>
  ({ id, name: id, state: 'idle', project: 'acme/shop', team_role: null, trigger_approvals: [], needs_you: false, needs_attention: false, capabilities: { fresh_start: false }, ...more }) as Session // prettier-ignore

export interface FakeHub {
  id: string
  /** the requests that changed something: method, path and body */
  sent: [string, unknown][]
  /** how often its list of triggers was read */
  reads: () => number
  triggers: Trigger[]
  sessions: Session[]
  /** one that was `down` answers from now on */
  back: () => void
}

/** A paired hub at `http://<name>.test` with these triggers. `timers: false`: one from before timers, which has no such
 *  address; `level`: what its timers can do; `node`: it is joined to a hub, whose lists it gives; `down`: it cannot be reached. */
export function fakeHub(
  name: string,
  {
    triggers = [],
    sessions = [session('builder')],
    runs = [],
    circle = [],
    timers = true,
    level = 1,
    modes = [],
    runtimes = [],
    node = false,
    down = false,
  }: Partial<Pick<FakeHub, 'triggers' | 'sessions'>> & {
    runs?: TriggerRun[]
    /** whom any trigger in the form would go round with */
    circle?: string[]
    timers?: boolean
    level?: number
    modes?: StartMode[]
    runtimes?: RuntimeInfo[]
    node?: boolean
    down?: boolean
  } = {},
): FakeHub {
  const url = `http://${name}.test`
  let reads = 0
  let away = down
  const daemon = useDaemonsStore.getState().add({ name, url, token: 'good' })
  const hub: FakeHub = { id: daemon.id, sent: [], reads: () => reads, triggers, sessions, back: () => void (away = false) }
  const note = async (request: Request) =>
    hub.sent.push([`${request.method} ${new URL(request.url).pathname}`, request.body ? await request.json() : null])
  const none = () => HttpResponse.json({ detail: 'Not Found' }, { status: 404 })
  server.use(
    http.get(`${url}/v1/sessions`, () => HttpResponse.json(hub.sessions)),
    http.get(`${url}/v1/hub`, () => HttpResponse.json({ url: node ? 'http://hub.test' : null, connected: node })),
    http.get(`${url}/v1/triggers/timers`, () => (timers ? HttpResponse.json({ available: true, level, zone: 'Europe/Berlin' }) : none())),
    http.get(`${url}/v1/triggers/start-modes`, () => HttpResponse.json(modes)),
    http.get(`${url}/v1/runtimes`, () => HttpResponse.json(runtimes)),
    http.get(`${url}/v1/nodes`, () => HttpResponse.json([])),
    http.get(`${url}/v1/triggers`, () => {
      reads++
      return HttpResponse.json(hub.triggers)
    }),
    http.get(`${url}/v1/triggers/:id/runs`, () => (timers ? HttpResponse.json(runs) : none())),
    http.get(`${url}/v1/triggers/:id/firings`, () => HttpResponse.json([])),
    http.patch(`${url}/v1/triggers/:id`, async ({ request, params }) => {
      await note(request)
      return HttpResponse.json(hub.triggers.find((t) => t.id === params.id))
    }),
    http.post(`${url}/v1/triggers`, async ({ request }) => {
      await note(request)
      const spec = hub.sent.at(-1)![1] as Trigger
      const made = { ...spec, id: spec.name, created_at: '', updated_at: '', content: '', approval: { state: 'approved' } } as Trigger
      hub.triggers = [...hub.triggers, made]
      return HttpResponse.json({ trigger: made, secret: spec.plan ? null : 'made-up-secret-1' }, { status: 201 })
    }),
    http.post(`${url}/v1/triggers/check`, () => HttpResponse.json({ round_with: circle, itself: false })),
    http.post(`${url}/v1/triggers/:id/full-pace`, async ({ request, params }) => {
      await note(request)
      hub.triggers = hub.triggers.map((t) => (t.id === params.id ? { ...t, slowed: null } : t))
      return HttpResponse.json(hub.triggers.find((t) => t.id === params.id))
    }),
    http.post(`${url}/v1/triggers/:id/approve`, async ({ request, params }) => {
      await note(request)
      hub.triggers = hub.triggers.map((t) => (t.id === params.id ? { ...t, approval: { ...t.approval, state: 'approved' } } : t))
      return HttpResponse.json(hub.triggers.find((t) => t.id === params.id) ?? null)
    }),
    http.get(`${url}/v1/triggers/:id/watched`, () =>
      HttpResponse.json(hub.sessions.map((s) => ({ session_id: s.id, name: s.name, machine: name, gone: !!s.archived_at }))),
    ),
    http.post(`${url}/v1/triggers/:id/run`, async ({ request }) => {
      await note(request)
      return HttpResponse.json({ detail: 'a run is already waiting' }, { status: 409 })
    }),
    http.delete(`${url}/v1/triggers/:id`, async ({ request, params }) => {
      await note(request)
      hub.triggers = hub.triggers.filter((t) => t.id !== params.id)
      return new HttpResponse(null, { status: 204 })
    }),
  )
  if (down) server.use(http.all(`${url}/*`, () => (away ? HttpResponse.error() : undefined)))
  return hub
}
