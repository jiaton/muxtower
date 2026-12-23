import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/input'
import { ink } from '@/components/ui/intents'
import { Label } from '@/components/ui/label'
import { AttachPickers, PhotoButton } from '@/features/terminal/components/composer-controls'
import { AttachmentRow } from '@/features/terminal/components/file-cards'
import { ImageCards } from '@/features/terminal/components/image-cards'
import { encodePictures, useAttachments } from '@/features/terminal/hooks/use-attachments'
import { imagesIn } from '@/features/terminal/images'
import type { ImageInput } from '@/lib/api/types'
import { attachmentDraft, forgetAttachments } from '@/lib/attachment-drafts'

/** The pictures of a session that is still to be started: the composer's own attachments, under an address of this
 *  dialog's. They stay until the dialog goes, so a start that fails still has them. */
export function useFirstPictures() {
  const [key] = useState(() => `new-session/${crypto.randomUUID()}`)
  const pictures = useAttachments(key)
  useEffect(() => () => forgetAttachments((k) => k === key), [key])
  /** For the request; undefined when the dialog went meanwhile. */
  const encode = async (): Promise<ImageInput[] | undefined> => {
    const draft = attachmentDraft(key)
    if (!draft) return []
    const images = await encodePictures(draft.pictures, draft.owner.signal).catch((e: unknown) => {
      if (draft.owner.signal.aborted) return undefined
      throw e
    })
    return images
  }
  const clear = () => forgetAttachments((k) => k === key)
  return { ...pictures, encode, clear }
}

/** The new session's first message: its text, and pictures where the agent takes them (`takes`), pasted, dropped or
 *  picked. Pictures added before another agent was chosen stay, and say they cannot go with that one. */
export function FirstMessage({
  text,
  onText,
  pictures,
  takes,
  agent,
  autoFocus,
}: {
  text: string
  onText: (text: string) => void
  pictures: ReturnType<typeof useFirstPictures>
  takes: boolean
  agent: string
  autoFocus: boolean
}) {
  const refs = {
    photos: useRef<HTMLInputElement>(null),
    camera: useRef<HTMLInputElement>(null),
    file: useRef<HTMLInputElement>(null),
  }
  const [refused, setRefused] = useState<ReactNode>(null)
  const attach = (list: FileList | null) => {
    const files = Array.from(list ?? [])
    const shown = takes ? imagesIn(files) : []
    setRefused(
      shown.length === files.length ? null : takes ? 'Only pictures can go with the first message.' : `${agent} takes no pictures here.`,
    )
    if (shown.length) void pictures.add(shown)
  }
  const count = pictures.items.length
  return (
    <div
      className="flex flex-col gap-2"
      onDragOver={(e) => e.dataTransfer.types.includes('Files') && e.preventDefault()}
      onDrop={(e) => {
        if (!e.dataTransfer.files.length) return
        e.preventDefault()
        attach(e.dataTransfer.files)
      }}
    >
      <Label>
        First message <span className={ink.aside}>optional, sent once it has started</span>
        <Textarea
          rows={3}
          value={text}
          onChange={(e) => onText(e.target.value)}
          autoFocus={autoFocus}
          placeholder="What it should do"
          onPaste={(e) => {
            if (!e.clipboardData.files.length) return
            e.preventDefault() // a screenshot or a copied file: not its file name typed
            attach(e.clipboardData.files)
          }}
          onKeyDown={(e) => {
            const picking = e.nativeEvent.isComposing || e.keyCode === 229
            if (e.key !== 'Enter' || e.shiftKey || picking) return
            e.preventDefault()
            e.currentTarget.form?.requestSubmit()
          }}
        />
      </Label>
      {count || pictures.pending ? (
        <AttachmentRow>
          <ImageCards items={pictures.items} pending={pictures.pending} onRemove={pictures.remove} />
        </AttachmentRow>
      ) : null}
      {takes ? (
        <div className="flex items-center">
          <AttachPickers refs={refs} onPicked={attach} />
          <PhotoButton picker={refs.photos} />
        </div>
      ) : null}
      {count && !takes ? (
        <Banner tone="warning">
          {agent} takes no pictures here.{' '}
          <Button variant="link" size={null} onClick={pictures.clear}>
            Remove {count === 1 ? 'the picture' : 'the pictures'}
          </Button>
        </Banner>
      ) : refused || pictures.error ? (
        <Banner tone="error">{pictures.error ?? refused}</Banner>
      ) : null}
    </div>
  )
}
