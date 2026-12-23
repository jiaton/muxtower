import { act, fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { forgetAttachments } from '@/lib/attachment-drafts'
import { addDaemon, wrapper } from '@/test/render'
import { DAEMON_URL, server } from '@/test/server'
import { useDrafts } from '../store'
import { InputBar } from './input-bar'

// jsdom decodes no pictures: one that fits is sent as it is anyway.
vi.mock('../images', async (actual) => ({
  ...(await actual<typeof import('../images')>()),
  shrink: async (file: Blob) => ({ blob: file, type: file.type }),
}))

beforeEach(() => {
  useDrafts.setState({ drafts: {}, quotes: {}, filled: {} })
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} })) // a desktop
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined }))
})
afterEach(() => {
  act(() => forgetAttachments(() => true))
  vi.unstubAllGlobals()
})

it('a message refused for its picture stays in the box, words and picture, with the reason', async () => {
  const refused = "this session can't take pictures yet: nothing was sent"
  const sent: unknown[] = []
  server.use(
    http.post(`${DAEMON_URL}/v1/sessions/s1/input`, async ({ request }) => {
      sent.push(await request.json())
      return HttpResponse.json({ detail: refused }, { status: 409 })
    }),
  )
  const daemon = addDaemon()
  const bar = (images: boolean) => <InputBar daemonId={daemon.id} sessionId="s1" images={images} />
  const { rerender } = render(bar(true), { wrapper: wrapper() })
  const box = () => screen.getByRole('textbox', { name: 'Message the agent' })
  const pictures = () => screen.getByRole('list', { name: 'Pictures' }).querySelectorAll('img')
  const shot = new File([new Uint8Array([137, 80, 78, 71])], 'shot.png', { type: 'image/png' })
  await act(async () => {
    fireEvent.paste(box(), { clipboardData: { files: [shot] } })
  })
  await vi.waitFor(() => expect(pictures()).toHaveLength(1))
  fireEvent.change(box(), { target: { value: 'what broke?' } })
  rerender(bar(false)) // the session became one that takes none, with the picture already in the box
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))

  expect(await screen.findByText(refused)).toBeInTheDocument()
  expect(sent).toEqual([expect.objectContaining({ text: 'what broke?', images: [{ media_type: 'image/png', data: 'iVBORw==' }] })])
  expect(box()).toHaveValue('what broke?')
  expect(pictures()).toHaveLength(1)
})
