import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { imageFile, imageFilename, saveImage } from './image-save'

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'
const ANDROID = 'Mozilla/5.0 (Linux; Android 15)'
const picture = () => new File(['png'], 'shot.png', { type: 'image/png' })
const image = () => Object.assign(document.createElement('img'), { src: 'blob:http://localhost/photo', alt: 'Chart' })

let clicked: HTMLAnchorElement[]
beforeEach(() => {
  clicked = []
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push(this)
  })
  URL.createObjectURL = vi.fn(() => 'blob:download')
  URL.revokeObjectURL = vi.fn()
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it.each([
  ['Picture 1', 'image/png', 'Picture 1.png'],
  ['photo.jpeg', 'image/jpeg', 'photo.jpeg'],
  ['/home/dev/acme/shots/login.png', 'image/png', 'login.png'],
  ['C:\\Users\\dev\\login.png', 'image/png', 'login.png'],
  ['../../.secret/', 'image/webp', 'secret.webp'],
  ['../..', 'image/svg+xml', 'image.svg'],
  ['', 'image/svg+xml', 'image.svg'],
  ['a:b?.png', 'image/png', 'a-b-.png'],
  ['shot\u202egnp.\n.png', 'image/png', 'shotgnp..png'],
  ['notes', '', 'notes'],
])('names %j (%s) %j', (title, type, name) => {
  expect(imageFilename(title, type)).toBe(name)
})

it('reads the picture shown, under its title', async () => {
  const fetched = vi.fn().mockResolvedValue({ ok: true, blob: async () => new Blob(['<svg/>'], { type: 'image/svg+xml;charset=utf-8' }) })
  vi.stubGlobal('fetch', fetched)
  const file = await imageFile(image(), 'docs/flow')
  expect(fetched).toHaveBeenCalledWith('blob:http://localhost/photo')
  expect([file?.name, file?.type, file?.size]).toEqual(['flow.svg', 'image/svg+xml', 6])
})

it('a picture that cannot be read is no file, and its address is never opened', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('gone')))
  expect(await imageFile(image(), 'Chart')).toBeNull()
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
  expect(await imageFile(image(), 'Chart')).toBeNull()
  expect(clicked).toEqual([])
})

function device(userAgent: string, share: () => Promise<void>, canShare = true) {
  const shared = vi.fn(share)
  vi.stubGlobal('navigator', { userAgent, maxTouchPoints: 5, share: shared, canShare: () => canShare })
  return shared
}

it('an iPhone opens its Share Sheet, and closing that saves nothing', async () => {
  const file = picture()
  const share = device(IPHONE, () => Promise.reject(new DOMException('closed', 'AbortError')))
  await saveImage(file)
  expect(share).toHaveBeenCalledWith({ files: [file] })
  expect(clicked).toEqual([])
})

it.each([
  ['another device', ANDROID, () => Promise.resolve(), true, 0],
  ['an iPhone that cannot share it', IPHONE, () => Promise.resolve(), false, 0],
  ['an iPhone whose Share Sheet fails', IPHONE, () => Promise.reject(new DOMException('no', 'NotAllowedError')), true, 1],
])('%s downloads it', async (_, userAgent, share, canShare, asked) => {
  const shared = device(userAgent, share, canShare)
  await saveImage(picture())
  expect(shared).toHaveBeenCalledTimes(asked)
  expect(clicked.map((a) => [a.download, a.href, a.target])).toEqual([['shot.png', 'blob:download', '']])
})
