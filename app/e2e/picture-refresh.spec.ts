import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { crc32, deflateSync } from 'node:zlib'
import { expect, test } from '@playwright/test'

/** A picture of one colour, 240 × 120. */
function png(...rgb: [number, number, number]): Buffer {
  const chunk = (name: string, data: Buffer) => {
    const body = Buffer.concat([Buffer.from(name), data])
    const out = Buffer.alloc(body.length + 8)
    out.writeUInt32BE(data.length, 0)
    body.copy(out, 4)
    out.writeUInt32BE(crc32(body), body.length + 4)
    return out
  }
  const head = Buffer.alloc(13)
  head.writeUInt32BE(240, 0)
  head.writeUInt32BE(120, 4)
  head.set([8, 2], 8)
  const line = Buffer.concat([Buffer.from([0]), Buffer.alloc(240 * 3, Buffer.from(rgb))])
  const lines = Buffer.concat(Array.from({ length: 120 }, () => line))
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'),
    chunk('IHDR', head),
    chunk('IDAT', deflateSync(lines)),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

// A real server: a route Playwright answers itself skips the browser's cache, which is what sends If-None-Match.
test('a picture written again is replaced in place, and one that was not is neither sent again nor moved', async ({ page }) => {
  let picture = { tag: '"one"', body: png(200, 40, 40) }
  const sent: number[] = []
  const daemon = createServer((req, res) => {
    res.setHeader('Access-Control-Allow-Origin', '*')
    res.setHeader('Access-Control-Allow-Headers', 'authorization')
    if (req.method === 'OPTIONS') return res.writeHead(204).end()
    if (!req.url!.startsWith('/v1/sessions/s1/media?')) return res.writeHead(404).end()
    res.setHeader('Cache-Control', 'private, no-cache')
    res.setHeader('ETag', picture.tag)
    const same = req.headers['if-none-match'] === picture.tag
    sent.push(same ? 304 : 200)
    if (same) return res.writeHead(304).end()
    res.writeHead(200, { 'Content-Type': 'image/png' }).end(picture.body)
  })
  await new Promise<void>((done) => daemon.listen(0, '127.0.0.1', done))
  try {
    const url = `http://127.0.0.1:${(daemon.address() as AddressInfo).port}`
    await page.goto(`/e2e/picture-refresh.html?daemon=${encodeURIComponent(url)}`)
    const img = page.getByRole('img', { name: 'plan.png' })
    await expect(img).toBeVisible({ timeout: 15_000 }) // the dev server's first load of the page
    await expect.poll(() => img.evaluate((el: HTMLImageElement) => el.naturalWidth)).toBe(240)
    await page.evaluate(() => document.fonts.ready)

    // Every frame from here on: the picture's box, and where the reply under it is.
    await page.evaluate(() => {
      const seen = ((window as unknown as { seen: Set<string> }).seen = new Set())
      const look = () => {
        const img = document.querySelector('img[alt="plan.png"]')
        const box = img?.getBoundingClientRect()
        const below = document.querySelector('[data-seq="2"]')?.getBoundingClientRect()
        seen.add(box && below ? `${box.width}x${box.height}, then ${below.top - box.top}` : 'no picture')
        requestAnimationFrame(look)
      }
      look()
    })
    const next = () => page.evaluate(() => window.dispatchEvent(new Event('next-reply')))
    const first = await img.getAttribute('src')
    const element = (await img.elementHandle())!

    await next()
    await expect.poll(() => sent).toEqual([200, 304])
    await expect(page.getByText('Reply 3.')).toBeVisible()
    expect(await img.getAttribute('src')).toBe(first)

    picture = { tag: '"two"', body: png(40, 40, 200) }
    await next()
    await expect.poll(() => img.getAttribute('src')).not.toBe(first)
    const colour = () =>
      img.evaluate((el: HTMLImageElement) => {
        const at = document.createElement('canvas').getContext('2d')!
        at.drawImage(el, 0, 0)
        return [...at.getImageData(5, 5, 1, 1).data].slice(0, 3)
      })
    await expect.poll(colour).toEqual([40, 40, 200])
    expect(sent).toEqual([200, 304, 200])
    // The same element all along: a placeholder in between can come and go between two frames.
    expect(await element.evaluate((el) => el.isConnected)).toBe(true)
    expect(await page.evaluate(() => [...(window as unknown as { seen: Set<string> }).seen])).toHaveLength(1)
  } finally {
    daemon.closeAllConnections()
    await new Promise((done) => daemon.close(done))
  }
})
