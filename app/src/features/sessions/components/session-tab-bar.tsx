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
import { Link, useNavigate } from '@tanstack/react-router'
import { memo, useCallback, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { useReducedMotion } from '@/components/ui/sortable'
import { StatusIcon } from '@/components/ui/status-icon'
import { TabStrip, TabStripItem } from '@/components/ui/tab-strip'
import { needsYou } from '@/lib/needs-you'
import { isAssistant, type SessionEntry } from '../model/facets'
import { TAB_PINS, tabKey, type SessionTab } from '../model/tabs'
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
 * Multi-tab bar for the right-side session pane on desktop/tablet. Shows live session status, unread/needs-you
 * emphasis, middle-click / × closing, and drag-to-reorder (plus Alt+←/→ from the keyboard).
 */
export function SessionTabBar({
  entries,
  open,
  loading = false,
  pins = TAB_PINS,
}: {
  entries: SessionEntry[]
  /** The session on screen. */
  open?: { daemonId: string; sessionId: string }
  loading?: boolean
  pins?: boolean
}) {
  const activeKey = open && tabKey(open.daemonId, open.sessionId)
  const navigate = useNavigate()
  const tabs = useSessionTabs((s) => s.tabs)
  const closeTab = useSessionTabs((s) => s.closeTab)
  const togglePinTab = useSessionTabs((s) => s.togglePinTab)
  const reorderTabs = useSessionTabs((s) => s.reorderTabs)
  const rowRef = useRef<HTMLDivElement>(null)
  const still = useReducedMotion()
  const [lifted, setLifted] = useState<{ id: string; width?: number } | null>(null)
  const droppedAt = useRef(Number.NEGATIVE_INFINITY)

  const entryByKey = useMemo(() => new Map(entries.map((e) => [tabKey(e.daemon.id, e.session.id), e])), [entries])
  const ids = useMemo(() => tabs.map((t) => t.key), [tabs])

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
  }, [activeKey, tabs.length])

  // The same functions at each draw, so that a tab is drawn again only when its own state changes.
  const openKey = useRef(activeKey)
  useLayoutEffect(() => {
    openKey.current = activeKey
  }, [activeKey])
  const focusTab = useRef<string | null>(null)
  const onClose = useCallback(
    (key: string, byKeyboard: boolean) => {
      const was = useSessionTabs.getState().tabs.findIndex((t) => t.key === key)
      const { tabs: left, closedActive, next } = closeTab(key, openKey.current)
      if (byKeyboard) focusTab.current = (left[was] ?? left.at(-1))?.key ?? null
      if (!closedActive) return
      if (next) {
        void navigate({
          to: '/d/$daemonId/s/$sessionId',
          params: { daemonId: next.daemonId, sessionId: next.sessionId },
          search: true,
        })
      } else {
        void navigate({ to: '/', search: true })
      }
    },
    [closeTab, navigate],
  )
  // Its × went with the tab a key closed: the keyboard goes on from the tab in its place.
  useLayoutEffect(() => {
    const key = focusTab.current
    if (!key) return
    focusTab.current = null
    rowRef.current?.querySelector<HTMLElement>(`[data-tab-id="${CSS.escape(key)}"] a`)?.focus()
  }, [tabs])
  const onStep = useCallback(
    (key: string, by: -1 | 1) => {
      const all = useSessionTabs.getState().tabs
      const target = all[all.findIndex((t) => t.key === key) + by]
      if (target) reorderTabs(key, target.key)
    },
    [reorderTabs],
  )
  const onClickCapture = useCallback((e: MouseEvent) => {
    if (performance.now() - droppedAt.current < 80) {
      e.preventDefault()
      droppedAt.current = Number.NEGATIVE_INFINITY
    }
  }, [])

  if (tabs.length < 2 && !(pins && tabs.some((t) => t.pinned))) return null

  const at = (id: UniqueIdentifier) => ids.indexOf(String(id)) + 1
  const nameOf = (id: UniqueIdentifier) => {
    const tab = tabs.find((t) => t.key === id)
    return tab ? viewOf(tab).label : ''
  }
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up ${nameOf(active.id)}, tab ${at(active.id)} of ${ids.length}.`,
    onDragOver: ({ active, over }) => (over && over.id !== active.id ? `Moved to place ${at(over.id)} of ${ids.length}.` : undefined),
    onDragEnd: ({ over }) => (over ? `Put at place ${at(over.id)} of ${ids.length}.` : 'Put back.'),
    onDragCancel: () => 'Put back where it was.',
  }

  const viewOf = (tab: SessionTab) => {
    const entry = entryByKey.get(tab.key)
    const label = entry?.session.name ?? tab.name ?? tab.sessionId
    const emphasis = Boolean(entry && (entry.session.unread || needsYou(entry.session)))
    const dim = Boolean(entry?.session.offline || (!entry && !loading))
    // Plain values, not a drawn icon: compared by `SortableSessionTab`.
    return {
      label,
      emphasis,
      dim,
      state: entry?.session.state,
      assistant: Boolean(entry && isAssistant(entry.session)),
      unread: Boolean(entry?.session.unread),
    }
  }

  const liftedTab = lifted ? tabs.find((t) => t.key === lifted.id) : undefined
  const liftedView = liftedTab ? viewOf(liftedTab) : undefined

  return (
    <TabStrip label="Open sessions" component="session tabs" scrollRef={rowRef}>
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
            reorderTabs(String(e.active.id), String(e.over.id))
          }
        }}
      >
        <SortableContext items={ids} strategy={horizontalListSortingStrategy}>
          {tabs.map((tab) => {
            const view = viewOf(tab)
            return (
              <SortableSessionTab
                key={tab.key}
                tab={tab}
                pinned={pins && Boolean(tab.pinned)}
                active={tab.key === activeKey}
                still={still}
                {...view}
                onTogglePin={pins ? togglePinTab : undefined}
                onClose={onClose}
                onStep={onStep}
                onClickCapture={onClickCapture}
              />
            )
          })}
        </SortableContext>
        <DragOverlay dropAnimation={still ? null : defaultDropAnimation}>
          {liftedTab && liftedView ? (
            <TabStripItem
              lifted
              active={liftedTab.key === activeKey}
              pinned={pins && Boolean(liftedTab.pinned)}
              label={liftedView.label}
              icon={iconOf(liftedView)}
              emphasis={liftedView.emphasis}
              dim={liftedView.dim}
              style={lifted?.width ? { width: lifted.width } : undefined}
            />
          ) : null}
        </DragOverlay>
      </DndContext>
    </TabStrip>
  )
}

interface TabView {
  label: string
  emphasis: boolean
  dim: boolean
  /** Undefined: its session is not listed, and it has no icon. */
  state?: SessionEntry['session']['state']
  assistant: boolean
  unread: boolean
}

const iconOf = ({ state, assistant, unread }: TabView) =>
  state ? <StatusIcon state={state} assistant={assistant} unread={unread} className="size-3.5" /> : null

type SessionTabProps = TabView & {
  tab: SessionTab
  pinned: boolean
  active: boolean
  still: boolean
  onTogglePin?: (key: string) => void
  onClose: (key: string, byKeyboard: boolean) => void
  onStep: (key: string, by: -1 | 1) => void
  onClickCapture: (e: MouseEvent) => void
}

/** Drawn again only when what it shows changes: on a session switch the tab left and the one opened. The drag's context
 *  changes for every tab when one is opened or closed, so only this shell hears it, not the tab it moves. */
const SortableSessionTab = memo(function SortableSessionTab(props: SessionTabProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: props.tab.key,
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
  tab,
  pinned,
  active,
  still,
  onTogglePin,
  onClose,
  onStep,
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
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault()
      onStep(tab.key, e.key === 'ArrowLeft' ? -1 : 1)
    }
  }
  return (
    <TabStripItem
      ref={setNodeRef}
      data-tab-id={tab.key}
      active={active}
      emphasis={emphasis}
      dim={dim}
      dragging={isDragging}
      label={label}
      icon={iconOf(view)}
      pinned={pinned}
      onTogglePin={onTogglePin && (() => onTogglePin(tab.key))}
      pinLabel={pinned ? `Unpin tab ${label}` : `Pin tab ${label}`}
      onClose={(byKeyboard) => onClose(tab.key, byKeyboard)}
      closeLabel={`Close ${label}`}
      onClickCapture={onClickCapture}
      onKeyDown={onKeyDown}
      dragProps={{ ...described, ...listeners }}
      style={{ transform, transition: still ? undefined : transition }}
      link={<Link to="/d/$daemonId/s/$sessionId" params={{ daemonId: tab.daemonId, sessionId: tab.sessionId }} search={true} />}
    />
  )
}, sameFace)
