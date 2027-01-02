// No rule in the app's stylesheets asks for the page's height (`height`, `aspect-ratio`, `orientation`, which is which of
// the two is greater), as the build gives them out: read in the CSS Tailwind makes of `src`, so a class is caught as a rule
// is, and in what packages bring. A phone's keyboard makes the page lower (`interactive-widget`, index.html), and a rule it
// crosses has the browser work out every style of the page anew, and load its fonts again, whatever page is open: with
// the browser slowed 4 times, 66 ms of styles each time instead of 7. Where the height matters, ask in the component (`useMediaQuery`, as
// `DialogFoot`).
import { createRequire } from 'node:module'
import { readdirSync, readFileSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { compile } from '@tailwindcss/node' // it and oxide come with @tailwindcss/vite, which makes the sheet with them
import { Scanner } from '@tailwindcss/oxide'

const APP = new URL('..', import.meta.url).pathname
const ASKS_HEIGHT = /@media[^{;]*(?:\bheight|-height|aspect-ratio|orientation)[^{;]*/gi
const resolve = createRequire(import.meta.url).resolve

/** What the page gets of a stylesheet of ours: Tailwind's, with the classes `src` uses. */
async function built(path) {
  const sheet = await compile(readFileSync(path, 'utf8'), { base: dirname(path), onDependency: () => {} })
  const scanner = new Scanner({ sources: [{ base: APP, pattern: '**/*', negated: false }, ...sheet.sources] })
  return sheet.build(scanner.scan())
}

const sheets = new Map([['index.html', readFileSync(join(APP, 'index.html'), 'utf8')]])
for (const entry of readdirSync(join(APP, 'src'), { recursive: true, withFileTypes: true })) {
  if (!entry.isFile() || !/\.tsx?$/.test(entry.name)) continue
  const from = join(entry.parentPath, entry.name)
  for (const [, spec] of readFileSync(from, 'utf8').matchAll(/^import '([^']+\.css)'/gm)) {
    const path = spec.startsWith('.') ? join(dirname(from), spec) : spec.startsWith('@/') ? join(APP, 'src', spec.slice(2)) : resolve(spec)
    const ours = !path.includes('/node_modules/')
    sheets.set(ours ? relative(APP, path) : spec, ours ? await built(path) : readFileSync(path, 'utf8'))
  }
}

let failures = 0
for (const [name, css] of sheets)
  for (const [rule] of css.matchAll(ASKS_HEIGHT)) {
    console.error(`${name}, as built: "${rule.trim()}" asks for the page's height`)
    failures++
  }
if (!sheets.has('src/styles/tokens.css') || !/\.sticky\b/.test(sheets.get('src/styles/tokens.css'))) {
  console.error('src/styles/tokens.css was not built: nothing was checked')
  failures++
}
if (failures) {
  console.error('\nA phone’s keyboard crosses such a rule, and every style of the page is worked out anew: ask with useMediaQuery instead.')
  process.exit(1)
}
