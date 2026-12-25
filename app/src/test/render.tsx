import { notifyManager, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useDaemonsStore } from '@/lib/daemons/store'
import { DAEMON_URL } from './server'

export const testClient = () => new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })

export function wrapper(client = testClient()) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

/** Once every query of `client` has its answer (or its error) and what follows is rendered. No time limit but the
 *  test's own: under load a `waitFor` gives up after its second, most of which a file's first role query takes
 *  (jsdom reads its default stylesheet for it). */
export async function answered(client: QueryClient): Promise<void> {
  do {
    await act(
      () =>
        new Promise<void>((resolve) => {
          const look = () => {
            if (client.isFetching()) return
            stop()
            notifyManager.schedule(resolve) // after the components, which are told in that queue
          }
          const stop = client.getQueryCache().subscribe(look)
          look()
        }),
    )
    // Rendered only as `act` ends: a query that starts from another's answer is asked then.
  } while (client.isFetching())
}

export function addDaemon(token: string | null = 'good') {
  useDaemonsStore.setState({ daemons: [] })
  return useDaemonsStore.getState().add({ name: 'box', url: DAEMON_URL, token })
}

/** For a test that renders a route's own component: the router plugin splits it into a chunk of its own
 *  (`autoCodeSplitting`), loaded on its first render, so a test would wait in a findBy for its modules to be
 *  transformed (seconds under load). Loaded once before, in `beforeAll` (with a timeout of its own, as
 *  loading), the tests time the page alone: `beforeAll(() => preloadRoute(Route), 60_000)`. */
export async function preloadRoute(route: { options: { component?: unknown } }): Promise<void> {
  await (route.options.component as { preload?: () => Promise<void> } | undefined)?.preload?.()
}
