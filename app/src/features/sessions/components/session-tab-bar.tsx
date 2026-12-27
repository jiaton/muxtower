import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  defaultDropAnimation,
  useSensor,
  useSensors,
  type Announcements,
  type DragEndEvent,
  type DragStartEvent,
  type KeyboardSensorOptions,
  type UniqueIdentifier,
} from '@dnd-kit/core'
import { restrictToHorizontalAxis } from '@dnd-kit/modifiers'
import { SortableContext, horizontalListSortingStrategy, sortableKeyboardCoordinates, useSortable } from '@dnd-kit/sortable'
import { CSS as DndCSS } from '@dnd-kit/utilities'
import { useIsMutating } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { useReducedMotion } from '@/components/ui/sortable'
import { StatusIcon } from '@/components/ui/status-icon'
import { TabStrip, TabStripItem, TabStripSkeleton } from '@/components/ui/tab-strip'
import { needsYou } from '@/lib/needs-you'
import { PIN, usePinSession } from '../api/use-session-marks'
import { useProjectColours } from '../api/use-project-colours'
import { useChooseTab } from '../hooks/use-choose-tab'
import type { SessionEntry } from '../model/facets'
import { movedTo } from '../model/project-order'
import { hear, orderTabs, orderToKeep, tabKey, tabPlaces, type Heard, type Tabs } from '../model/tabs'
import { useSessionTabs } from '../tabs-store'

const DRAG_PX = 6
const LIFT_MS = 250
const LIFT_TOLERANCE_PX = 8

/** Kept as they are: for options made anew dnd-kit gives every tab something new, and all of them draw. */
const MOUSE = { activationConstraint: { distance: DRAG_PX } }
const TOUCH = { activationConstraint: { delay: LIFT_MS, tolerance: LIFT_TOLERANCE_PX } }
const KEYBOARD: KeyboardSensorOptions = {
  coordinateGetter: sortableKeyboardCoordinates,
  keyboardCodes: { start: ['Space'], cancel: ['Escape'], end: ['Space'] },
}
const MODIFIERS = [restrictToHorizontalAxis]
const INSTRUCTIONS = {
  draggable: 'To move a tab, press Space, then the left and right arrows, then Space to put it down, or Escape to put it back.',
}

/**
 * The pinned sessions as tabs, over the open one: each with its live state, its name and its project; the × unpins it. Put
 * in order by dragging one (Space and the arrows from the keyboard; Alt+←/→ stay the browser's Back and Forward).
 */
export function SessionTabBar({
  entries,
  tabs,
  open,
  loading = false,
  projectOrder,
  orderKnown,
}: {
  entries: SessionEntry[]
  /** The pinned ones among them (`tabsOf`). */
  tabs: Tabs
  /** The session on screen. */
  open?: { daemonId: string; sessionId: string }
  /** Some of the sessions are still to come. */
  loading?: boolean
  /** The owner's order of projects, and whether it is known yet. */
  projectOrder: string[]
  orderKnown: boolean
}) {
  const activeKey = open && tabKey(open.daemonId, open.sessionId)
  const choose = useChooseTab()
  const { mutate: pin } = usePinSession()
  const hues = useProjectColours()
  const kept = useSessionTabs((s) => s.order)
  const setOrder = useSessionTabs((s) => s.setOrder)
  const rowRef = useRef<HTMLDivElement>(null)
  const still = useReducedMotion()
  const [lifted, setLifted] = useState<{ id: string; width?: number } | null>(null)
  const [waited, setWaited] = useState(false)
  const droppedAt = useRef(Number.NEGATIVE_INFINITY)

  const order = useMemo(() => orderTabs(kept, entries, projectOrder), [kept, entries, projectOrder])
  const ids = useMemo(() => order.filter((key) => tabs.has(key)), [order, tabs])
  const places = useMemo(() => tabPlaces(tabs, entries), [tabs, entries])
  // Kept once all that decides the first order is here, and no pin is on its way: one put back keeps its place. Not on a
  // change of the order itself: that was this window's drag, or another window (`orderToKeep`).
  const pinning = useIsMutating({ mutationKey: PIN }) > 0
  const heard = useRef<Heard>(new Map())
  useEffect(() => {
    if (loading || !orderKnown || pinning) return
    const before = heard.current
    heard.current = hear(before, entries)
    const next = orderToKeep(useSessionTabs.getState().order, before, heard.current, entries, projectOrder)
    if (next) setOrder(next)
  }, [loading, orderKnown, pinning, entries, projectOrder, setOrder])

  const sensors = useSensors(useSensor(MouseSensor, MOUSE), useSensor(TouchSensor, TOUCH), useSensor(KeyboardSensor, KEYBOARD))

  // Keep the active tab visible inside the horizontal scroll row when switching sessions. Measured at the next frame,
  // before its paint: read during the commit it forced a layout of the whole page in the middle of a switch.
  useLayoutEffect(() => {
    const show = () => {
      const el = rowRef.current
      const activeEl = el?.querySelector<HTMLElement>('[data-tab-active="true"]')
      if (!el || !activeEl) return
      const left = activeEl.getBoundingClientRect().left - el.getBoundingClientRect().left + el.scrollLeft
      const width = activeEl.getBoundingClientRect().width
      if (left < el.scrollLeft || left + width > el.scrollLeft + el.clientWidth) {
        el.scrollLeft = left - el.clientWidth / 2 + width / 2
      }
    }
    const frame = requestAnimationFrame(show)
    return () => cancelAnimationFrame(frame)
  }, [activeKey, ids.length])

  // The same functions at each draw, so that a tab is drawn again only when its own state changes.
  const now = useRef({ ids, tabs })
  useLayoutEffect(() => {
    now.current = { ids, tabs }
  }, [ids, tabs])
  const focusTab = useRef<string | null>(null)
  const onUnpin = useCallback(
    (key: string, byKeyboard: boolean) => {
      const { ids, tabs } = now.current
      const { daemon, session } = tabs.get(key)!
      const at = ids.indexOf(key)
      if (byKeyboard) focusTab.current = ids[at + 1] ?? ids[at - 1] ?? null
      pin({ daemonId: daemon.id, sessionId: session.id, pinned: false })
    },
    [pin],
  )
  // Its × went with the tab a key unpinned: the keyboard goes on from the tab in its place.
  useLayoutEffect(() => {
    const key = focusTab.current
    if (!key) return
    focusTab.current = null
    rowRef.current?.querySelector<HTMLElement>(`[data-tab-id="${CSS.escape(key)}"] a`)?.focus()
  }, [ids])
  const onClickCapture = useCallback((e: MouseEvent) => {
    if (performance.now() - droppedAt.current < 80) {
      e.preventDefault()
      droppedAt.current = Number.NEGATIVE_INFINITY
    }
  }, [])

  // Tabs were here last time, and will be again: their room is held. Once: a hub that does not answer is asked again and
  // again, each time as if for the first.
  if (!loading && !waited) setWaited(true)
  if (!ids.length) return loading && !waited && kept.length ? <TabStripSkeleton tabs={Math.min(kept.length, 10)} /> : null

  const at = (id: UniqueIdentifier) => ids.indexOf(String(id)) + 1
  const nameOf = (id: UniqueIdentifier) => tabs.get(String(id))?.session.name ?? ''
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${nameOf(active.id)}, tab ${at(active.id)} of ${ids.length}.`,
    onDragOver: ({ active, over }) => (over && over.id !== active.id ? `Moved to place ${at(over.id)} of ${ids.length}.` : undefined),
    onDragEnd: ({ over }) => (over ? `Put at place ${at(over.id)} of ${ids.length}.` : 'Put back.'),
    onDragCancel: () => 'Put back where it was.',
  }

  const viewOf = (key: string): TabView => {
    const { session } = tabs.get(key)!
    const { short, full, project } = places.get(key)!
    // Plain values, not a drawn icon: compared by `SortableSessionTab`.
    return {
      label: session.name,
      short,
      full,
      hue: (project && hues[project]) || null,
      emphasis: session.unread || needsYou(session),
      dim: Boolean(session.offline),
      state: session.state,
      unread: session.unread,
    }
  }

  const liftedView = lifted && tabs.has(lifted.id) ? viewOf(lifted.id) : undefined

  return (
    <TabStrip label="Pinned sessions" component="session tabs" scrollRef={rowRef}>
      <DndContext
        sensors={sensors}
        modifiers={MODIFIERS}
        accessibility={{ announcements, screenReaderInstructions: INSTRUCTIONS }}
        autoScroll={{ threshold: { x: 0.15, y: 0 }, acceleration: 8 }}
        onDragStart={(e: DragStartEvent) => {
          const width = e.active.rect.current.initial?.width
          setLifted({ id: String(e.active.id), width: width ? Math.round(width) : undefined })
        }}
        onDragCancel={() => setLifted(null)}
        onDragEnd={(e: DragEndEvent) => {
          setLifted(null)
          if (!(e.activatorEvent instanceof KeyboardEvent)) droppedAt.current = performance.now()
          if (e.over && e.active.id !== e.over.id) {
            setOrder(movedTo(order, ids, String(e.active.id), ids.indexOf(String(e.over.id))))
          }
        }}
      >
        <SortableContext items={ids} strategy={horizontalListSortingStrategy}>
          {ids.map((key) => {
            const { daemon, session } = tabs.get(key)!
            return (
              <SortableSessionTab
                key={key}
                id={key}
                daemonId={daemon.id}
                sessionId={session.id}
                active={key === activeKey}
                still={still}
                {...viewOf(key)}
                onChoose={choose}
                onUnpin={onUnpin}
                onClickCapture={onClickCapture}
              />
            )
          })}
        </SortableContext>
        <DragOverlay dropAnimation={still ? null : defaultDropAnimation}>
          {lifted && liftedView ? (
            <TabStripItem
              lifted
              active={lifted.id === activeKey}
              label={liftedView.label}
              place={liftedView}
              icon={iconOf(liftedView)}
              emphasis={liftedView.emphasis}
              dim={liftedView.dim}
              style={lifted.width ? { width: lifted.width } : undefined}
            />
          ) : null}
        </DragOverlay>
      </DndContext>
    </TabStrip>
  )
}

interface TabView {
  label: string
  /** Where it belongs (`TabPlace`), and its project's colour. */
  short: string
  full: string
  hue: number | null
  emphasis: boolean
  dim: boolean
  state: SessionEntry['session']['state']
  unread: boolean
}

const iconOf = ({ state, unread }: TabView) => <StatusIcon state={state} unread={unread} className="size-3.5" />

type SessionTabProps = TabView & {
  /** Its `tabKey`. */
  id: string
  daemonId: string
  sessionId: string
  active: boolean
  still: boolean
  onChoose: (key: string, daemonId: string, sessionId: string) => void
  onUnpin: (key: string, byKeyboard: boolean) => void
  onClickCapture: (e: MouseEvent) => void
}

/** Drawn again only when what it shows changes: on a session switch the tab left and the one opened. The drag's context
 *  changes for every tab when one is pinned or unpinned, so only this shell hears it, not the tab it moves. */
const SortableSessionTab = memo(function SortableSessionTab(props: SessionTabProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: props.id,
    transition: props.still ? null : undefined,
  })
  return (
    <TabFace
      {...props}
      setNodeRef={setNodeRef}
      attributes={attributes}
      listeners={listeners}
      transform={DndCSS.Translate.toString(transform)}
      transition={transition}
      isDragging={isDragging}
    />
  )
})

type TabFaceProps = SessionTabProps &
  Pick<ReturnType<typeof useSortable>, 'setNodeRef' | 'attributes' | 'listeners' | 'transition' | 'isDragging'> & {
    transform: string | undefined
  }

/** `transition` says how a tab moves: dnd-kit gives every tab a new one when a tab is added, also where nothing moves. */
const sameFace = (a: TabFaceProps, b: TabFaceProps) =>
  (Object.keys(b) as (keyof TabFaceProps)[]).every((k) => a[k] === b[k] || (k === 'transition' && !a.transform && !b.transform))

const TabFace = memo(function TabFace({
  id,
  daemonId,
  sessionId,
  active,
  still,
  onChoose,
  onUnpin,
  onClickCapture,
  setNodeRef,
  attributes,
  listeners,
  transform,
  transition,
  isDragging,
  ...view
}: TabFaceProps) {
  // A link stays a link to a screen reader: only how to move it is added.
  const { role: _role, 'aria-roledescription': _description, 'aria-pressed': _pressed, ...described } = attributes
  const { label, emphasis, dim } = view
  return (
    <TabStripItem
      ref={setNodeRef}
      data-tab-id={id}
      active={active}
      emphasis={emphasis}
      dim={dim}
      dragging={isDragging}
      label={label}
      place={view}
      icon={iconOf(view)}
      onRemove={(byKeyboard) => onUnpin(id, byKeyboard)}
      removeLabel={`Unpin ${label}`}
      onClickCapture={onClickCapture}
      dragProps={{ ...described, ...listeners }}
      style={{ transform, transition: still ? undefined : transition }}
      link={
        <Link
          to="/d/$daemonId/s/$sessionId"
          params={{ daemonId, sessionId }}
          search={true}
          onClick={(e) => {
            if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return // a drag's end, or the browser's own
            e.preventDefault()
            onChoose(id, daemonId, sessionId)
          }}
        />
      }
    />
  )
}, sameFace)
