import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState, type ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ImageViewer } from './image-viewer'
import { VideoPlayer } from './video'

function Viewer({ onPage }: { onPage?: () => void }) {
  const [index, setIndex] = useState<number | null>(1)
  return (
    <div onPointerDown={onPage} onPointerUp={onPage}>
      <ImageViewer
        count={3}
        index={index}
        onIndexChange={setIndex}
        onClose={() => setIndex(null)}
        title={(i) => `Picture ${i + 1}`}
        slide={(i) => <img alt={`slide ${i + 1}`} />}
      />
    </div>
  )
}

it('steps with the arrow keys and says where it is, at either end staying put', () => {
  render(<Viewer />)
  expect(screen.getByText('2 / 3')).toBeInTheDocument()
  const dialog = screen.getByRole('dialog')
  fireEvent.keyDown(dialog, { key: 'ArrowRight' })
  expect(screen.getByAltText('slide 3')).toBeInTheDocument()
  fireEvent.keyDown(dialog, { key: 'ArrowRight' }) // the last: stays
  expect(screen.getByText('3 / 3')).toBeInTheDocument()
  fireEvent.keyDown(dialog, { key: 'ArrowLeft' })
  fireEvent.keyDown(dialog, { key: 'ArrowLeft' })
  expect(screen.getByText('1 / 3')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Next' }))
  expect(screen.getByText('2 / 3')).toBeInTheDocument()
})

it('goes on with a swipe, which never reaches the page under it, and closes on Esc', () => {
  const page = vi.fn()
  render(<Viewer onPage={page} />)
  const stage = screen.getByTestId('image-stage')
  fireEvent.pointerDown(stage, { clientX: 300, clientY: 100, pointerId: 1 })
  fireEvent.pointerMove(stage, { clientX: 150, clientY: 110, pointerId: 1 })
  fireEvent.pointerUp(stage, { clientX: 150, clientY: 110, pointerId: 1 })
  expect(screen.getByText('3 / 3')).toBeInTheDocument() // swiped left: the next
  expect(page).not.toHaveBeenCalled() // the Pager (views) never saw it
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('zooms in on a double tap, and out on another', () => {
  render(<Viewer />)
  const stage = screen.getByTestId('image-stage')
  const tap = () => {
    fireEvent.pointerDown(stage, { clientX: 100, clientY: 100, pointerId: 1 })
    fireEvent.pointerUp(stage, { clientX: 100, clientY: 100, pointerId: 1 })
  }
  tap()
  tap()
  expect((stage.firstElementChild as HTMLElement).style.transform).toContain('scale(2)')
  tap()
  tap()
  expect((stage.firstElementChild as HTMLElement).style.transform).toBe('')
})

function VideoViewer() {
  const [index, setIndex] = useState<number | null>(0)
  return (
    <ImageViewer
      count={2}
      index={index}
      onIndexChange={setIndex}
      onClose={() => setIndex(null)}
      title={(i) => `Item ${i + 1}`}
      slide={(i) => (i === 0 ? <VideoPlayer src="blob:clip" label="clip.webm" /> : <img alt="slide 2" />)}
    />
  )
}

/** The player as laid out: 400 px tall from the top of the page. */
function placeVideo() {
  const video = screen.getByLabelText('clip.webm', { selector: 'video' })
  video.getBoundingClientRect = () => ({
    top: 0,
    bottom: 400,
    left: 0,
    right: 600,
    width: 600,
    height: 400,
    x: 0,
    y: 0,
    toJSON: () => ({}),
  })
  return video
}

it('pauses a video it moves away from, by swipe, key or arrow, and on close', () => {
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  render(<VideoViewer />)
  const video = placeVideo()
  fireEvent.pointerDown(video, { clientX: 400, clientY: 100, pointerId: 1 })
  fireEvent.pointerMove(video, { clientX: 250, clientY: 105, pointerId: 1 })
  fireEvent.pointerUp(video, { clientX: 250, clientY: 105, pointerId: 1 })
  expect(screen.getByText('2 / 2')).toBeInTheDocument() // a swipe on the picture still turns
  expect(pause).toHaveBeenCalledTimes(1)
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'ArrowLeft' })
  expect(screen.getByText('1 / 2')).toBeInTheDocument()
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(pause).toHaveBeenCalledTimes(2) // leaving slide 2 (no video there) paused nothing; closing on the video did
  pause.mockRestore()
})

it('leaves taps and drags on its controls to the player: no capture, no zoom, no swipe', () => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  render(<VideoViewer />)
  const video = placeVideo()
  const capture = vi.fn()
  screen.getByTestId('image-stage').setPointerCapture = capture
  for (let i = 0; i < 2; i++) {
    fireEvent.pointerDown(video, { clientX: 300, clientY: 200, pointerId: 1 })
    fireEvent.pointerUp(video, { clientX: 300, clientY: 200, pointerId: 1 })
  }
  expect(capture).not.toHaveBeenCalled() // a captured pointer's click would land on the stage, not the player
  expect((screen.getByTestId('image-stage').firstElementChild as HTMLElement).style.transform).toBe('') // no zoom
  fireEvent.pointerDown(video, { clientX: 400, clientY: 380, pointerId: 1 }) // on the controls: scrubbing
  fireEvent.pointerMove(video, { clientX: 100, clientY: 380, pointerId: 1 })
  fireEvent.pointerUp(video, { clientX: 100, clientY: 380, pointerId: 1 })
  expect(screen.getByText('1 / 2')).toBeInTheDocument()
  vi.restoreAllMocks()
})

it('zooms on mouse wheel and trackpad pinch (ctrl+wheel) and blocks native Safari gesture zoom, only within the image stage', () => {
  render(<Viewer />)
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement

  expect(fireEvent(screen.getByRole('dialog'), new WheelEvent('wheel', { deltaY: -100, cancelable: true }))).toBe(true)
  expect(fireEvent(stage, new WheelEvent('wheel', { deltaX: 80, deltaY: -10, cancelable: true }))).toBe(true)
  expect(fireEvent(screen.getByRole('dialog'), new Event('gesturestart', { cancelable: true }))).toBe(true)
  expect(inner.style.transform).toBe('')

  const wheelIn = new WheelEvent('wheel', { deltaY: -120, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheelIn)
  expect(wheelIn.defaultPrevented).toBe(true)
  expect(inner.style.transform).toContain('scale(')

  const wheelOut = new WheelEvent('wheel', { deltaY: 120, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheelOut)
  expect(wheelOut.defaultPrevented).toBe(true)
  expect(inner.style.transform).toBe('')

  const wheel = new WheelEvent('wheel', { deltaY: -80, ctrlKey: true, clientX: 100, clientY: 100, cancelable: true })
  fireEvent(stage, wheel)
  expect(wheel.defaultPrevented).toBe(true)
  expect(inner.style.transform).toContain('scale(')

  const touches = [1, 2].map((identifier) => ({ identifier, clientX: identifier * 100, clientY: 100, target: stage }))
  fireEvent.touchStart(stage, { touches, changedTouches: touches, targetTouches: touches })
  const gesture = new Event('gesturestart', { cancelable: true })
  fireEvent(stage, gesture)
  expect(gesture.defaultPrevented).toBe(true)
})

it.each([1, 2])('leaves the whole video slide native, including letterbox and player keys (lift %i first)', (first) => {
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  render(<VideoViewer />)
  const video = placeVideo()
  const stage = screen.getByTestId('image-stage')
  const inner = stage.firstElementChild as HTMLElement
  stage.setPointerCapture = vi.fn()
  expect(fireEvent.keyDown(video, { key: 'ArrowRight' })).toBe(true)
  expect(fireEvent.keyDown(screen.getByRole('dialog'), { key: 'ArrowRight', altKey: true })).toBe(true)
  for (const target of [video, inner, stage]) {
    expect(fireEvent(target, new WheelEvent('wheel', { deltaY: -100, cancelable: true }))).toBe(true)
    expect(fireEvent(target, new WheelEvent('wheel', { ctrlKey: true, deltaY: -80, cancelable: true }))).toBe(true)
    expect(fireEvent(target, new Event('gesturechange', { cancelable: true }))).toBe(true)
    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(target, { clientX: 150, clientY: 100, pointerId: 1 })
      fireEvent.pointerUp(target, { clientX: 150, clientY: 100, pointerId: 1 })
    }
    fireEvent.pointerDown(target, { clientX: 150, clientY: 100, pointerId: 1 })
    fireEvent.pointerDown(target, { clientX: 250, clientY: 100, pointerId: 2 })
    fireEvent.pointerUp(target, { clientX: 200, clientY: 100, pointerId: first })
    fireEvent.pointerMove(target, { clientX: 20, clientY: 100, pointerId: 3 - first })
    fireEvent.pointerUp(target, { clientX: 20, clientY: 100, pointerId: 3 - first })
    expect(inner.style.transform).toBe('')
    expect(screen.getByText('1 / 2')).toBeInTheDocument()
  }
  expect(stage.setPointerCapture).not.toHaveBeenCalled()
  vi.restoreAllMocks()
})

describe('a finger held on a picture', () => {
  // jsdom has no PointerEvent: keep what the stage reads of one
  class FakePointerEvent extends MouseEvent {
    pointerId: number
    pointerType: string
    isPrimary = true
    constructor(type: string, init: PointerEventInit = {}) {
      super(type, { bubbles: true, cancelable: true, ...init })
      this.pointerId = init.pointerId ?? 1
      this.pointerType = init.pointerType ?? 'touch'
    }
  }
  const clicked: string[] = []
  const reads = new Map<string, (blob: Blob | null) => void>()

  beforeEach(() => {
    clicked.length = 0
    reads.clear()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    vi.stubGlobal('PointerEvent', FakePointerEvent)
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (url: string) =>
          new Promise((resolve) => reads.set(url, (blob) => resolve(blob ? { ok: true, blob: async () => blob } : { ok: false }))),
      ),
    )
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.download)
    })
    URL.createObjectURL = vi.fn(() => 'blob:saved')
    URL.revokeObjectURL = vi.fn()
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  const names = ['first', 'second']
  const closed = vi.fn()
  function Pictures({ slide }: { slide?: () => ReactNode }) {
    const [index, setIndex] = useState<number | null>(0)
    return (
      <ImageViewer
        count={2}
        index={index}
        onIndexChange={setIndex}
        onClose={closed}
        title={(i) => `shots/${names[i]}.png`}
        slide={slide ?? ((i) => <img key={i} src={`blob:${names[i]}`} alt={names[i]} />)}
      />
    )
  }
  const stage = () => screen.getByTestId('image-stage')
  const pointer = (type: string, init: PointerEventInit = {}) =>
    fireEvent(stage(), new FakePointerEvent(type, { clientX: 100, clientY: 100, ...init }))
  const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
  const hold = async () => {
    pointer('pointerdown')
    await wait(460)
    pointer('pointerup')
  }
  const read = async (name: string, blob: Blob | null = new Blob(['png'], { type: 'image/png' })) => {
    reads.get(`blob:${name}`)!(blob)
    await wait(0)
  }
  const saveItem = () => screen.getByRole('menuitem')

  it('offers to save it, once it is read, under its own name alone', async () => {
    render(<Pictures />)
    await hold()
    expect(saveItem()).toHaveAttribute('aria-disabled', 'true')
    await read('first')
    expect(saveItem()).toHaveTextContent('Save image')
    fireEvent.click(saveItem())
    await wait(0)
    expect(clicked).toEqual(['first.png'])
    expect(screen.queryByRole('menu')).toBeNull()
    expect(screen.getByRole('dialog')).toHaveFocus()
  })

  it('says so when it cannot be read', async () => {
    render(<Pictures />)
    await hold()
    await read('first', null)
    expect(saveItem()).toHaveTextContent('This picture can’t be saved')
    fireEvent.click(saveItem())
    expect(clicked).toEqual([])
  })

  it('Esc closes the menu alone, and the arrow keys stay its own', async () => {
    render(<Pictures />)
    await hold()
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'ArrowRight' })
    expect(screen.getByRole('img', { name: 'first', hidden: true })).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' })
    await wait(0)
    expect(screen.queryByRole('menu')).toBeNull()
    expect(closed).not.toHaveBeenCalled()
  })

  it('the arrow keys work again when the gallery moves on under the menu', async () => {
    const turn = vi.fn()
    const at = (index: number) => (
      <ImageViewer
        count={3}
        index={index}
        onIndexChange={turn}
        onClose={closed}
        title={() => 'Gallery'}
        slide={(i) => <img src={`blob:${i}`} alt="" />}
      />
    )
    const { rerender } = render(at(0))
    await hold()
    rerender(at(1))
    await wait(0)
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'ArrowRight' })
    expect(turn).toHaveBeenCalledWith(2)
  })

  it('a picture read late is never saved as the next one', async () => {
    render(<Pictures />)
    await hold()
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' })
    await wait(0)
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'ArrowRight' })
    await hold()
    await read('first')
    expect(saveItem()).toHaveAttribute('aria-disabled', 'true')
    await read('second')
    fireEvent.click(saveItem())
    await wait(0)
    expect(clicked).toEqual(['second.png'])
  })

  it.each([
    ['a finger that moves', () => pointer('pointermove', { clientX: 130 })],
    ['a second finger', () => pointer('pointerdown', { pointerId: 2, clientX: 200 })],
    ['a finger lifted sooner', () => pointer('pointerup')],
  ])('%s opens nothing', async (_, then) => {
    render(<Pictures />)
    pointer('pointerdown')
    then()
    await wait(500)
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it.each([
    ['a mouse', undefined, 'mouse'],
    ['a video', () => <video />, 'touch'],
    ['a picture not loaded (an icon in its place)', () => <svg />, 'touch'],
  ])('%s opens nothing', async (_, slide, pointerType) => {
    render(<Pictures slide={slide} />)
    pointer('pointerdown', { pointerType })
    await wait(500)
    expect(screen.queryByRole('menu')).toBeNull()
  })
})
