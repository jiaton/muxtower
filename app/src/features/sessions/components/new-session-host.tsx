import { useNewSessionRequest } from '../store'
import { NewSessionDialog } from './new-session-dialog'

/** The new-session dialog for a request made elsewhere (`useNewSessionRequest`: "New session here" on a
 *  session, a list header's +), mounted once with the app's shell. Closed, it stays
 *  mounted until the next request: a session still starting is yet to join its project and open. */
export function NewSessionHost() {
  const { preset, open, n, close } = useNewSessionRequest()
  return preset ? <NewSessionDialog key={n} open={open} preset={preset} onOpenChange={(open) => open || close(n)} /> : null
}
