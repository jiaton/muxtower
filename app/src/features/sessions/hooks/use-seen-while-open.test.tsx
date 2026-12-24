import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Session } from '@/lib/api/types'
import { TOUCH_QUERY } from '@/lib/use-media-query'
import { useSeenWhileOpen } from './use-seen-while-open'

const sendRead = vi.fn()
vi.mock('../api/use-session-marks', () => ({ useSendRead: () => sendRead }))

const session = (overrides: Partial<Session> = {}): Session => ({ id: 's1', unread: false, archived_at: null, ...overrides }) as Session

describe('useSeenWhileOpen', () => {
  afterEach(() => {
    sendRead.mockReset()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('skips marking read while the window is unfocused, and marks read once focused', () => {
    vi.useFakeTimers()
    let focused = false
    vi.spyOn(document, 'hasFocus').mockImplementation(() => focused)
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')

    const { rerender } = renderHook(({ s }) => useSeenWhileOpen('d1', s), {
      initialProps: { s: session({ unread: false }) },
    })
    expect(sendRead).not.toHaveBeenCalled()

    vi.advanceTimersByTime(60_000)
    expect(sendRead).not.toHaveBeenCalled()

    rerender({ s: session({ unread: true }) })
    expect(sendRead).not.toHaveBeenCalled()

    focused = true
    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    expect(sendRead).toHaveBeenCalledWith({ daemonId: 'd1', sessionId: 's1', read: true })
  })

  it('says so every half minute, and stops once the window loses the focus or the page is hidden', () => {
    vi.useFakeTimers()
    const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    const visible = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    renderHook(() => useSeenWhileOpen('d1', session()))
    vi.advanceTimersByTime(60_000)
    expect(sendRead).toHaveBeenCalledTimes(3) // as it opened, and twice since
    focus.mockReturnValue(false)
    vi.advanceTimersByTime(60_000)
    focus.mockReturnValue(true)
    visible.mockReturnValue('hidden')
    vi.advanceTimersByTime(60_000)
    window.dispatchEvent(new Event('focus'))
    expect(sendRead).toHaveBeenCalledTimes(3)
    visible.mockReturnValue('visible')
    document.dispatchEvent(new Event('visibilitychange'))
    expect(sendRead).toHaveBeenCalledTimes(4)
  })

  it.each([
    { touch: true, visible: true, read: true }, // iOS: opened from a notification, scrolled, never tapped
    { touch: true, visible: false, read: false },
    { touch: false, visible: true, read: false },
  ])('without the focus: touch $touch, visible $visible → read $read', ({ touch, visible, read }) => {
    vi.stubGlobal('matchMedia', (query: string) => ({ matches: touch && query === TOUCH_QUERY }))
    vi.spyOn(document, 'hasFocus').mockReturnValue(false)
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue(visible ? 'visible' : 'hidden')
    const { rerender } = renderHook(({ s }) => useSeenWhileOpen('d1', s), { initialProps: { s: session() } })
    expect(sendRead).toHaveBeenCalledTimes(read ? 1 : 0) // as it opens
    rerender({ s: session({ unread: true }) })
    expect(sendRead).toHaveBeenCalledTimes(read ? 2 : 0) // with news
  })

  it('never reads an archived session, nor one left', () => {
    vi.spyOn(document, 'hasFocus').mockReturnValue(true)
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    renderHook(() => useSeenWhileOpen('d1', session({ archived_at: '2026-10-18T11:00:00Z' })))
    window.dispatchEvent(new Event('focus'))
    expect(sendRead).not.toHaveBeenCalled()
    renderHook(() => useSeenWhileOpen('d1', session())).unmount()
    sendRead.mockReset()
    window.dispatchEvent(new Event('focus'))
    expect(sendRead).not.toHaveBeenCalled()
  })
})
