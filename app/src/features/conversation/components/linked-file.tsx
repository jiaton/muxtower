import { Download, RotateCw } from 'lucide-react'
import { createContext, useCallback, useRef, useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { CodeActionContext, CodeBlock } from '@/components/ui/code-block'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { ImageViewer } from '@/components/ui/image-viewer'
import { Spinner } from '@/components/ui/indicators'
import { ink } from '@/components/ui/intents'
import { MarkdownFile } from '@/components/ui/markdown'
import { VideoPlayer } from '@/components/ui/video'
import type { LinkedFile } from '@/lib/api/types'
import { cn } from '@/lib/cn'
import { filePath } from '@/lib/file-link'
import { formatSize } from '@/lib/file-name'
import { useObjectUrl } from '@/lib/use-object-url'
import { linkedProblem, mayRetry, useDownloadLinked, useLinkedContent, useLinkedFile, type FileLink } from '../api/use-linked-file'

/** A larger file is not loaded by the tap that opens it: its size is said, and it is asked for (a phone may be on
 *  mobile data). */
export const ASK_OVER_BYTES = 5_000_000

/** Opens the file that the reply `seq` links as `link`. None outside a conversation whose daemon can. */
export const OpenLinked = createContext<((seq: number, link: string) => void) | null>(null)

/** Around a conversation: a file one of its replies links opens over it, one at a time. Closed, the focus is on the
 *  link again and the conversation where it was. */
export function LinkedFiles({ daemonId, sessionId, children }: { daemonId: string; sessionId: string; children: ReactNode }) {
  const [shown, setShown] = useState<FileLink | null>(null)
  const opener = useRef<HTMLElement | null>(null)
  const taps = useRef(0)
  const open = useCallback(
    (seq: number, link: string) => {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
      setShown({ daemonId, sessionId, seq, link, opened: ++taps.current })
    },
    [daemonId, sessionId],
  )
  const close = () => {
    setShown(null)
    // The viewer took the sheet's place: neither knows where the focus was at first.
    setTimeout(() => opener.current?.isConnected && opener.current.focus({ preventScroll: true }))
  }
  return (
    <OpenLinked.Provider value={open}>
      {children}
      {shown ? (
        <LinkedFileView key={shown.opened} at={shown} onClose={close} onRetry={() => setShown({ ...shown, opened: ++taps.current })} />
      ) : null}
    </OpenLinked.Provider>
  )
}

const nameIn = (link: string) => (filePath(link) ?? link).split('/').pop() || 'File'

/** One tap shows it: what it is first (its real path and size, which stay over the content), then its content. */
function LinkedFileView({ at, onClose, onRetry }: { at: FileLink; onClose: () => void; onRetry: () => void }) {
  const info = useLinkedFile(at)
  const [asked, setAsked] = useState(false)
  const file = info.data
  const tooLarge = !!file && file.size > file.max_size
  const showable = !!file && !tooLarge && file.kind !== 'other'
  const shows = showable && (asked || file.size <= ASK_OVER_BYTES)
  const content = useLinkedContent(at, shows ? file : undefined)
  const save = useDownloadLinked(at)
  const url = useObjectUrl(file?.kind === 'image' || file?.kind === 'video' ? content.data?.blob : undefined)
  const problem = info.error ?? content.error
  const reads = shows && !problem
  const head = file ? (
    <Head file={file} action={tooLarge ? null : <DownloadButton file={file} save={save} />} failed={save.error} />
  ) : undefined

  if (file && reads && (file.kind === 'image' || file.kind === 'video'))
    return (
      <ImageViewer
        count={1}
        index={0}
        onIndexChange={() => undefined}
        onClose={onClose}
        title={() => file.name}
        description={() => head}
        slide={() =>
          !url ? (
            <Spinner label="Loading" />
          ) : file.kind === 'video' ? (
            <VideoPlayer src={url} label={file.name} />
          ) : (
            <img src={url} alt={file.name} draggable={false} />
          )
        }
      />
    )
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        fill={reads && 'padded'} // tall only for something to read
        title={file?.name ?? nameIn(at.link)}
        description={head}
        className={reads ? 'sm:max-w-3xl' : undefined}
      >
        {problem ? (
          <Banner
            tone="error"
            action={
              mayRetry(problem) ? (
                <Button size="sm" variant="ghost" onClick={onRetry}>
                  <RotateCw aria-hidden /> Retry
                </Button>
              ) : undefined
            }
          >
            <span className="min-w-0 flex-1 wrap-anywhere">{linkedProblem(problem)}</span>
          </Banner>
        ) : !file ? (
          <Loading />
        ) : tooLarge ? (
          <p className={ink.hint}>Too large to open or download: its machine sends at most {formatSize(file.max_size)}.</p>
        ) : shows ? (
          // The conversation offers its code to be run: not a file's, which may be anyone's.
          <CodeActionContext.Provider value={null}>
            <Content file={file} text={content.data?.text} />
          </CodeActionContext.Provider>
        ) : showable ? (
          <Button className="self-start" onClick={() => setAsked(true)}>
            Show ({formatSize(file.size)})
          </Button>
        ) : (
          <p className={ink.hint}>This kind of file is not shown here. Download it to open it in another app.</p>
        )}
      </DialogContent>
    </Dialog>
  )
}

const Loading = () => (
  <div className="flex justify-center py-8">
    <Spinner label="Loading" />
  </div>
)

function Content({ file, text }: { file: LinkedFile; text: string | undefined }) {
  if (text === undefined) return <Loading />
  if (text === '') return <p className={ink.hint}>The file is empty.</p>
  if (file.kind === 'markdown')
    return (
      <div className={ink.body}>
        <MarkdownFile>{text}</MarkdownFile>
      </div>
    )
  // As it is written, whatever it is: a page (HTML, SVG) as its source.
  return (
    <CodeBlock file copyLabel="Copy the file">
      {text}
    </CodeBlock>
  )
}

/** Where the file really is, whole, to be read and copied, and its size. In a paragraph: only spans. */
function Head({ file, action, failed }: { file: LinkedFile; action: ReactNode; failed: Error | null }) {
  return (
    <span className="flex flex-col gap-1">
      <span className={cn(ink.codeSmall, 'max-h-24 overflow-y-auto wrap-anywhere select-text')}>{file.path}</span>
      <span className="flex items-center gap-2">
        <span className={ink.count}>{formatSize(file.size)}</span>
        {action}
      </span>
      {failed ? (
        <span role="alert" className={ink.noteDanger}>
          {linkedProblem(failed)}
        </span>
      ) : null}
    </span>
  )
}

function DownloadButton({ file, save }: { file: LinkedFile; save: ReturnType<typeof useDownloadLinked> }) {
  return (
    <Button
      size="sm"
      variant="secondary"
      disabled={save.isPending}
      aria-label={`${save.isError ? 'Retry downloading' : 'Download'} ${file.name}`}
      onClick={() => save.mutate(file)}
    >
      {save.isPending ? <Spinner /> : <Download aria-hidden />}
      {save.isError ? 'Retry' : 'Download'}
    </Button>
  )
}
