import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'
import { filePath } from './file-link'

// The daemon's own cases (`daemon/tests/test_file_links.py`); vitest runs in app/.
const cases = JSON.parse(readFileSync('../daemon/tests/file_links.json', 'utf8')) as {
  links: { link: string; path: string | null }[]
}

it.each(cases.links)('reads $link as the daemon does', ({ link, path }) => {
  expect(filePath(link)).toBe(path)
})

it('takes no link longer than the daemon does', () => {
  expect(filePath('a'.repeat(4096))).not.toBeNull()
  expect(filePath('a'.repeat(4097))).toBeNull()
})
