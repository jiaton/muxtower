import { useMemo, type ComponentProps, type ReactElement, type ReactNode } from 'react'
import ReactMarkdown, { defaultUrlTransform, type Components } from 'react-markdown'
import remarkCjkFriendly from 'remark-cjk-friendly'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/cn'
import { CodeBlock } from './code-block'
import { remarkCjkAutolink } from './markdown-autolink'
import { filePath } from '@/lib/file-link'
import { FILE_ADDRESS } from '@/lib/unescaped'
import { MarkdownImage, NoWebPictures, PlacedPictures } from './markdown-image'
import { FileLinks, MarkdownLink, MarkdownQuote } from './markdown-link'
import { remarkFormulas } from './markdown-math'
import { MathFormula } from './math-formula'

type Tag = 'h3' | 'h4' | 'h5' | 'p' | 'ul' | 'ol' | 'li' | 'th' | 'td'

/** An element with our classes; react-markdown's `node` prop stays off the DOM. */
const styled = (Tag: Tag, className: string) =>
  function Styled({ node: _node, ...props }: ComponentProps<Tag> & { node?: unknown }) {
    return <Tag className={className} {...(props as object)} />
  }

const components: Components = {
  h1: styled('h3', 'mt-1 text-base font-semibold'),
  h2: styled('h3', 'mt-1 text-base font-semibold'),
  h3: styled('h4', 'mt-1 font-semibold'),
  h4: styled('h5', 'font-semibold'),
  h5: styled('h5', 'font-semibold'),
  h6: styled('h5', 'font-semibold'),
  p: styled('p', 'leading-relaxed'),
  ul: styled('ul', 'list-disc space-y-0.5 pl-5'),
  ol: styled('ol', 'list-decimal space-y-0.5 pl-5'),
  li: styled('li', 'pl-0.5 [&>input]:mr-1.5'),
  blockquote: MarkdownQuote,
  pre: (props) => (
    <CodeBlock
      {...props}
      className="overflow-x-auto rounded-md bg-surface-muted p-2.5 font-mono text-xs leading-snug [&_code]:bg-transparent [&_code]:p-0"
    />
  ),
  th: styled('th', 'border border-border bg-surface-muted px-2 py-1 text-left font-medium'),
  td: styled('td', 'border border-border px-2 py-1 align-top'),
  a: MarkdownLink,
  img: ({ node: _node, ...props }) => <MarkdownImage {...props} />,
  code: ({ node: _node, className, children }) => (
    <code className={cn('rounded bg-surface-muted px-1 py-0.5 font-mono', className)}>{children}</code>
  ),
  span: ({ node, ...props }) => {
    const source = node?.properties.dataFormula
    if (typeof source !== 'string') return <span {...props} />
    const display = source.startsWith('$$') || source.startsWith('\\[')
    const width = source.startsWith('$') && !display ? 1 : 2
    return <MathFormula source={source} tex={source.slice(width, -width)} display={display} />
  },
  hr: () => <hr className="border-border" />,
  table: ({ node: _node, children }) => (
    <div className="overflow-x-auto">
      <table className="min-w-full border-collapse text-xs">{children}</table>
    </div>
  ),
}

/** Agents' replies are Markdown (GitHub flavour: tables, task lists, strikethrough). Raw HTML in them
 *  is shown as text, never rendered. Wide tables and code scroll on their own, never the page; code blocks
 *  have a Copy button. */
export function Markdown({ children, className }: { children: string; className?: ComponentProps<'div'>['className'] }) {
  return <Drawn className={className}>{parsed(children).elements}</Drawn>
}

function Drawn({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn('flex min-w-0 flex-col gap-2 break-words', className)}>{children}</div>
}

/** A Markdown file, opened to be read: it may be anyone's, so it loads nothing from the web (its pictures are named),
 *  its links to files open nothing, and what it was parsed into is not kept once it closes. */
export function MarkdownFile({ children }: { children: string }) {
  const { elements } = useMemo(() => parse(children), [children])
  return (
    <NoWebPictures value>
      <FileLinks value={null}>
        <PlacedPictures value={null}>
          <Drawn>{elements}</Drawn>
        </PlacedPictures>
      </FileLinks>
    </NoWebPictures>
  )
}

/** The addresses of the pictures a text puts in place, as `PlacedPictures` is given them: none quoted as code. */
export const picturesIn = (text: string): readonly string[] => (text.includes('![') ? parsed(text).pictures : NONE)
const NONE: readonly string[] = []

/** A file's address stays: a picture's, to be drawn as its file (`mediaAt`), and a link's, to be opened as one
 *  (`MarkdownLink`; `doc.md:12` too, which looks like a scheme). Any other address is as safe as before. */
const urlTransform = (url: string, key: string) =>
  (key === 'src' ? FILE_ADDRESS.test(url) : key === 'href' && filePath(url) !== null) ? url : defaultUrlTransform(url)

interface Parsed {
  elements: ReactElement
  pictures: string[]
}

type HtmlNode = { type: string; tagName?: string; properties?: Record<string, unknown>; children?: HtmlNode[] }
/** Notes the address of each picture in the tree. */
const notePictures = (found: string[]) => () => {
  const look = (node: HtmlNode) => {
    if (node.tagName === 'img' && typeof node.properties?.src === 'string') found.push(node.properties.src)
    node.children?.forEach(look)
  }
  return look
}

const PLUGINS = [remarkGfm, remarkCjkAutolink, remarkCjkFriendly]
/** How many texts keep what they were parsed into: a long conversation's replies (400 items at most),
 *  with room for a few others. */
const KEEP = 600
const kept = new Map<string, Parsed>()

function parse(text: string): Parsed {
  const math = text.includes('$') || text.includes('\\(') || text.includes('\\[')
  const pictures: string[] = []
  const elements = ReactMarkdown({
    children: text,
    remarkPlugins: math ? [...PLUGINS, [remarkFormulas, text]] : PLUGINS,
    rehypePlugins: text.includes('![') ? [notePictures(pictures)] : undefined,
    urlTransform,
    components,
  })
  return { elements, pictures }
}

/** A text's elements, parsed once (`ReactMarkdown` is a plain function of its text: the same text gives
 *  the same elements, which can be drawn again anywhere): a conversation opened again, or a reply scrolled
 *  back into view in a long one, is not parsed again. The latest `KEEP` texts are kept. */
function parsed(text: string): Parsed {
  let done = kept.get(text)
  if (done) kept.delete(text)
  else done = parse(text)
  kept.set(text, done)
  if (kept.size > KEEP) kept.delete(kept.keys().next().value!)
  return done
}
