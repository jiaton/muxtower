import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react'
import { useListMemory } from '../store'

/** Keeps a scroll container's position per `key` (e.g. the list's query): leaving and coming back,
 *  or hiding and showing the pane (phones), lands where the reader was. `ready`: content is there.
 *  Put back once, and not where the reader scrolled first: content that comes later (a computer reached directly while
 *  its hub is away) moves the place with it, by the browser's own hand, which the kept one would undo. */
export function useScrollMemory(ref: RefObject<HTMLElement | null>, key: string, active: boolean, ready: boolean) {
  /** The key whose place the container has. */
  const placed = useRef<string | undefined>(undefined)

  useLayoutEffect(() => {
    const el = ref.current
    if (!active) placed.current = undefined
    if (!el || !active || !ready || placed.current === key) return
    placed.current = key
    el.scrollTop = useListMemory.getState().positions[key] ?? 0
  }, [ref, key, active, ready])

  useEffect(() => {
    const el = ref.current
    if (!el || !active) return
    const save = () => {
      placed.current = key
      useListMemory.setState((s) => ({ positions: { ...s.positions, [key]: el.scrollTop } }))
    }
    el.addEventListener('scroll', save, { passive: true })
    return () => el.removeEventListener('scroll', save)
  }, [ref, key, active])
}
