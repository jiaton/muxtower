import { useEffect, useState } from 'react'
import { SPLIT_QUERY, useMediaQuery } from '@/lib/use-media-query'

/** The key of a dialog open over the Triggers page. Folding the phone turns the page into a sheet, which opens over
 *  whatever was open already; under a new key the dialog opens again, over it. One render after the sheet: two dialogs
 *  opened at once each hide the other from a screen reader. What must not be lost is kept by the component that draws
 *  the dialog, not inside it. */
export function useLayer() {
  const split = useMediaQuery(SPLIT_QUERY)
  const [layer, setLayer] = useState(split)
  useEffect(() => setLayer(split), [split])
  return layer ? 'pane' : 'sheet'
}
