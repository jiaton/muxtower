import { QueryClientProvider } from '@tanstack/react-query'
import { createRoot } from 'react-dom/client'
import { ConversationView } from '@/features/conversation/components/conversation-view'
import { reply } from '@/demo/scenes/session'
import { useDaemonsStore } from '@/lib/daemons/store'
import { queryClient } from '@/lib/query'
import '@/styles/tokens.css'

// A conversation with a picture, its bytes from the daemon the spec runs (`?daemon=`). `next-reply` adds a reply.
const url = new URLSearchParams(location.search).get('daemon')!
useDaemonsStore.setState({ daemons: [] })
const daemon = useDaemonsStore.getState().add({ name: 'box', url, token: 'made-up' })
const items = [
  reply(1, { text: 'Drawn.', media: [{ source: 'file', kind: 'image', path: 'out/plan.png' }] }),
  reply(2, { text: 'Below it.' }),
]
const root = createRoot(document.getElementById('root')!)
const draw = () =>
  root.render(
    <QueryClientProvider client={queryClient}>
      <ConversationView items={[...items]} source={{ daemonId: daemon.id, sessionId: 's1' }} />
    </QueryClientProvider>,
  )
draw()
window.addEventListener('next-reply', () => {
  items.push(reply(items.length + 1, { text: `Reply ${items.length + 1}.` }))
  draw()
})
