import { lazy, Suspense } from 'react'
import { optionalImport } from '@/lib/optional-import'

type Formula = { source: string; tex: string; display: boolean }

function Source({ source }: Formula) {
  return <span className="whitespace-pre-wrap wrap-anywhere">{source}</span>
}

const Rendered = lazy(async () => {
  const loaded = await optionalImport(() => import('./katex-render'))
  if (!loaded) return { default: Source }
  return {
    default: function Equation(props: Formula) {
      const html = loaded.renderMath(props.tex, props.display)
      if (!html) return <Source {...props} />
      return (
        <span className={props.display ? 'block max-w-full overflow-x-auto' : 'inline-block max-w-full overflow-x-auto align-middle'}>
          <span className="relative inline-block w-max min-w-full align-top">
            {/* Native copy and SelectionAction both read the original delimiters and whitespace once. */}
            <span aria-hidden="true" className="absolute inset-0 overflow-clip text-transparent whitespace-pre select-all">
              {props.source}
            </span>
            <span className="pointer-events-none select-none" dangerouslySetInnerHTML={{ __html: html }} />
          </span>
        </span>
      )
    },
  }
})

export function MathFormula(props: Formula) {
  if (props.tex.length > 4096) return <Source {...props} />
  return (
    <Suspense fallback={<Source {...props} />}>
      <Rendered {...props} />
    </Suspense>
  )
}
