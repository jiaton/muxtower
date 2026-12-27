import { createBrowserHistory, createMemoryHistory, type RouterHistory } from '@tanstack/react-router'

/** The demo's: its route is the address's hash, and nothing but it. The router's own `createHashHistory` adds the page's
 *  query to the route whenever it reads the address back (Back, a dialog's entry in the history): under `?pins`,
 *  `#/?chip=ops` became a group "ops?pins", which there is none of. */
export const createHashHistory = (): RouterHistory =>
  createBrowserHistory({
    parseLocation: () => {
      const read = createMemoryHistory({ initialEntries: [location.hash.slice(1) || '/'] }).location // parsed by the router
      return { ...read, state: history.state ?? read.state }
    },
    createHref: (href) => `${location.pathname}${location.search}#${href}`,
  })
