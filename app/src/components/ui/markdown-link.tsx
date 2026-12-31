import { createContext, useContext, type ComponentProps, type ReactNode } from 'react'
import type { ExtraProps } from 'react-markdown'
import { filePath } from '@/lib/file-link'

/** Opens a file a text links (`link` as the text has it). Given by whoever knows whose text it is and on which
 *  machine; none: such links are plain text. */
export type OpenFile = (link: string) => void
export const FileLinks = createContext<OpenFile | null>(null)

const LINK = 'text-accent underline underline-offset-2'

type Node = ExtraProps['node']
const hasPicture = (node: Node): boolean =>
  !!node?.children.some((child) => child.type === 'element' && (child.tagName === 'img' || hasPicture(child)))

/** Markdown's `[text](address)`. One to the web opens there. One to a file is a button that opens it (`FileLinks`), or
 *  plain text: the app's own address does not have it. A picture in such a link is its own button. */
export function MarkdownLink({ node, href, children }: { node?: Node; href?: string; children?: ReactNode }) {
  const open = useContext(FileLinks)
  if (href === undefined || filePath(href) === null)
    return (
      <a href={href} target="_blank" rel="noreferrer noopener" className={LINK}>
        {children}
      </a>
    )
  if (!open || hasPicture(node)) return <>{children}</>
  return (
    // As the words around it: it wraps with them.
    <button type="button" onClick={() => open(href)} className={`${LINK} inline cursor-pointer text-left wrap-anywhere`}>
      {children}
    </button>
  )
}

/** A quote: someone else's words, whose links to files open nothing. */
export function MarkdownQuote({ node: _node, ...props }: ComponentProps<'blockquote'> & { node?: unknown }) {
  return (
    <FileLinks.Provider value={null}>
      <blockquote className="border-l-2 border-border pl-3 text-fg-muted" {...props} />
    </FileLinks.Provider>
  )
}
