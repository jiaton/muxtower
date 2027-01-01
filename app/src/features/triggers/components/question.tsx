import { useId, type ReactNode } from 'react'
import { ink } from '@/components/ui/intents'

/** One of the form's questions: its name over what answers it. */
export function Question({ title, children }: { title: string; children: ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <h3 id={id} className={ink.label}>
        {title}
      </h3>
      {children}
    </section>
  )
}

/** What is wrong with the field it stands under; nothing when nothing is. */
export const Wrong = ({ children }: { children?: string }) =>
  children ? (
    <span role="alert" className={ink.noteDanger}>
      {children}
    </span>
  ) : null
