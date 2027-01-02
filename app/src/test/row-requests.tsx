import { createMemoryHistory, createRootRoute, createRoute, createRouter, RouterProvider } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { vi } from 'vitest'

/** jsdom lays nothing out, so a row's request never counts as fitting. Here each is drawn `lines()` high, of which it shows
 *  four at most. Put back by `vi.restoreAllMocks()`. */
export function drawRowRequests(lines: () => number = () => 1) {
  const LINE = 16
  const high = (most: number) =>
    function (this: Element) {
      return this.hasAttribute('data-row-request') ? Math.min(lines(), most) * LINE : 0
    }
  vi.spyOn(Element.prototype, 'clientHeight', 'get').mockImplementation(high(4))
  vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(high(Infinity))
}

/** A router round `children`, for what links to a session; `at` says where it is. */
export function routed(children: () => ReactNode, path = '/') {
  const root = createRootRoute({ component: children })
  const session = createRoute({ getParentRoute: () => root, path: '/d/$daemonId/s/$sessionId' })
  const home = createRoute({ getParentRoute: () => root, path: '/' })
  const router = createRouter({ routeTree: root.addChildren([home, session]), history: createMemoryHistory({ initialEntries: [path] }) })
  return { router, page: <RouterProvider router={router as never} /> }
}
