import { Outlet, createFileRoute, useMatch } from '@tanstack/react-router'
import { Archive, BellOff, CheckCheck, EyeOff, RotateCcw, SearchX } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import { Drawer, DrawerContent } from '@/components/ui/drawer'
import { EmptyState } from '@/components/ui/empty-state'
import { Pane, PaneBody, PaneHeader } from '@/components/ui/pane'
import { rowTitle } from '@/features/approval/components/docked-prompt'
import { RowAnswer } from '@/features/approval/components/row-answer'
import { offersApprove } from '@/features/approval/model/request-cut'
import { Onboarding } from './-onboarding'
import { DaemonAlerts } from '@/features/sessions/components/daemon-alerts'
import { FirstVisitPrompt } from '@/features/settings/components/first-visit-prompt'
import { ArchiveTools } from '@/features/sessions/components/archive-tools'
import { InterruptedBanner } from '@/features/sessions/components/interrupted'
import { ExpiredLogins } from '@/features/daemons/components/expired-logins'
import { ListChips } from '@/features/sessions/components/list-chips'
import { ListMenu, ScopeChip, SearchField } from '@/features/sessions/components/list-controls'
import { useSidebarPull } from '@/features/sessions/hooks/use-sidebar-pull'
import { usePageBesideList } from '@/lib/use-page-beside-list'
import { useLayoutDrawer } from '@/lib/layout-drawer'
import { NewSessionButton } from '@/features/sessions/components/new-session-button'
import { SessionList } from '@/features/sessions/components/session-list'
import { SessionTabBar } from '@/features/sessions/components/session-tab-bar'
import { ListSkeleton } from '@/features/sessions/components/list-skeleton'
import { Loading, Skeleton } from '@/components/ui/skeleton'
import { useListFollow } from '@/features/sessions/follow-store'
import { ListAside } from '@/features/sessions/components/list-aside'
import { useListAfter } from '@/features/sessions/hooks/use-list-after'
import { useTabOrder } from '@/features/sessions/hooks/use-tab-order'
import { useChooseTab } from '@/features/sessions/hooks/use-choose-tab'
import { TitleSwipe } from '@/features/sessions/components/title-swipe'
import { useSessionTabs } from '@/features/sessions/tabs-store'
import { useNotificationStart } from '@/features/sessions/hooks/use-notification-start'
import { useOpenedHere } from '@/features/sessions/hooks/use-opened-here'
import { useChipSwitch } from '@/features/sessions/hooks/use-chip-switch'
import { useScrollMemory } from '@/features/sessions/hooks/use-scroll-memory'
import { useSessionEntries } from '@/features/sessions/hooks/use-session-entries'
import { runtimeLabel } from '@/lib/agent-state'
import { promptOf } from '@/lib/continues'
import { useSettling } from '@/features/sessions/hooks/use-settling'
import { tabKey, tabKeyOf, tabsOf, type Tabs } from '@/features/sessions/model/tabs'
import { belongingsOf } from '@/features/sessions/model/belongs'
import { folderSplitsOf } from '@/features/sessions/model/folder-split'
import { entryKey, isAssistant, type SessionEntry } from '@/features/sessions/model/facets'
import { keptEntries, keptGroups } from '@/features/sessions/model/kept'
import { facetsOf } from '@/features/sessions/model/counts'
import { filterEntries, groupEntries, queryTitle } from '@/features/sessions/model/query'
import { foldForks } from '@/features/sessions/model/forks'
import { foldSideChats } from '@/features/sessions/model/side-chats'
import { narrowsChip, parseListSearch, toQuery } from '@/features/sessions/model/search'
import { useChipGroupsState } from '@/features/sessions/api/use-chip-groups'
import { useProjectOrderState, useSaveProjectOrder } from '@/features/sessions/api/use-project-order'
import { chipMembers, withoutDeletedChip } from '@/features/sessions/model/chip-groups'
import { ProjectChips } from '@/features/sessions/components/project-chips'
import { useKeepLookedAt } from '@/features/sessions/looked-at-store'
import { useListMemory, useListPrefs } from '@/features/sessions/store'
import { usePhoneStrip, useTabsShown } from '@/features/sessions/tabs-room'
import { cn } from '@/lib/cn'
import { ResizeHandle } from '@/components/ui/resize-handle'
import { LIST_WIDTH_MIN, LIST_WIDTH_MAX, MAIN_MIN_WIDTH, paneStyle, useLayoutPrefs, usePanes } from '@/lib/layout-prefs'
import { useControlSize } from '@/lib/use-control-size'
import { look } from '@/components/ui/intents'
import { HeaderLinks, ShowPanes, ShowSidebarOver } from './-panes'
import { PlanUsageChip } from '@/features/plan-usage/components/plan-usage-chip'

export const Route = createFileRoute('/_sessions')({ validateSearch: parseListSearch, component: SessionsLayout })

/**
 * The session list next to the open session (from `md`), or on phones the list alone and, while a
 * session is open, the list as a drawer over it (its header's menu button opens it). The list stays
 * mounted while a session is open, and keeps its scroll position per query.
 */
const NO_TABS: Tabs = new Map()

function SessionsLayout() {
  const search = Route.useSearch()
  const { groups: chipGroups, known: chipGroupsKnown, answered: chipGroupsAnswered } = useChipGroupsState()
  const { order: hubsOrder, shown: projectOrder, known: orderKnown, answered: orderAnswered } = useProjectOrderState()
  const saveOrder = useSaveProjectOrder()
  const group = useListPrefs((s) => s.group)
  const { entries, daemons, loading } = useSessionEntries()
  const settling = useSettling(!loading && orderKnown && chipGroupsKnown)
  // Its params only, kept while equal: the layout draws again when another session opens, not on each step
  // of the router's navigation (the match itself is a new object at each).
  const open = useMatch({
    from: '/_sessions/d/$daemonId/s/$sessionId',
    shouldThrow: false,
    select: (m) => ({ params: m.params }),
  })
  const panes = usePanes(Boolean(open))
  const listPane = useRef<HTMLElement>(null)
  const params = open?.params
  // What the list shows, its header included: the page's address, for a chosen tab once its conversation is drawn. What
  // is chosen in it goes on from the address (`search`).
  const at = useListAfter(
    useMemo(() => ({ search, open: params }), [search, params]),
    panes.split && !panes.listInDrawer,
    listPane,
  )
  // The same object while the search and the chips are (what is given it is drawn again only on a change).
  const query = useMemo(
    () => ({ ...toQuery(at.search, group), chip: chipMembers(at.search.chip, chipGroups) ?? undefined }), // the second chip row's
    [at.search, group, chipGroups],
  )
  const controlSize = useControlSize()
  // A pinned session has a tab or a place in the list's Pinned group, by this alone: both are drawn from it at once.
  const tabsShown = useTabsShown()
  const pinned = useMemo(() => tabsOf(entries), [entries])
  const phoneStrip = usePhoneStrip()
  const tabs = tabsShown || phoneStrip ? pinned : NO_TABS
  const { order, ids } = useTabOrder({ entries, tabs: pinned, loading, projectOrder: hubsOrder, orderKnown })
  const chooseTab = useChooseTab(entries, chipGroups)
  // Along the title bar, with a finger, wherever tabs are switched on: also where there is no room to show them.
  const swipes = useSessionTabs((s) => s.enabled)
  const openPage = useRef<HTMLDivElement>(null)
  const tabbed = (e: SessionEntry) => tabs.has(tabKeyOf(e))
  const asDrawer = panes.listInDrawer // beside an open session the layout leaves out, as on a phone
  // A tab of the list's own strip, as one of its rows: from the drawer in place of the drawer's own entry in the history.
  const inPlace = useRef(asDrawer)
  useLayoutEffect(() => {
    inPlace.current = asDrawer
  }, [asDrawer])
  const chooseInList = useCallback((key: string) => chooseTab(key, { replace: inPlace.current }), [chooseTab])
  const dockedList = panes.split && !asDrawer
  const splitContainer = useRef<HTMLDivElement>(null)
  const listWidth = useLayoutPrefs((s) => s.listWidth)
  const setListWidth = useLayoutPrefs((s) => s.setListWidth)
  const sidebarOver = panes.listInDrawer && !panes.split // a phone: the sidebar is a drawer over the list's
  useSidebarPull(listPane, panes.sidebarAlone || sidebarOver, sidebarOver) // a swipe right on the list: the sidebar, one level up
  const listRef = useRef<HTMLDivElement>(null)
  const listKey = JSON.stringify(query)
  const drawerOpen = useLayoutDrawer((s) => s.open)
  const setDrawer = useLayoutDrawer((s) => s.setOpen)
  const setPull = useLayoutDrawer((s) => s.setPull)
  const setSidebarSlot = useLayoutDrawer((s) => s.setSidebarSlot)
  const withSidebar = asDrawer && panes.split // the sidebar beside the list in the drawer, as they dock
  useScrollMemory(listRef, listKey, !asDrawer || drawerOpen, !loading)
  // Todo's address, and Triggers', says nothing of the list. Beside it the list shows All sessions, and that counts; with
  // one pane at a time it is a page of its own, and what the list showed before it does.
  const pageOpen = usePageBesideList()
  const listLeft = pageOpen && !panes.split
  useEffect(() => {
    if (!listLeft) useListMemory.setState({ lastSearch: search })
  }, [search, listLeft])

  const visible = useMemo(() => filterEntries(entries, query), [entries, query])
  const facets = useMemo(() => facetsOf(entries), [entries])
  const selectedKey = at.open ? entryKey(at.open.daemonId, at.open.sessionId) : undefined
  const chooseChip = useChipSwitch(listRef, {
    search,
    entries,
    groups: chipGroups,
    projectOrder,
    tabbed,
    // A list still to come is a chosen tab's: it holds the session.
    open: open ? { ...open.params, listed: at.search !== search || visible.some((e) => e.key === selectedKey) } : undefined,
    beside: panes.split && panes.shown !== 'session', // where a session shows beside the list
  })
  // On a phone the list is a page of its own: back on it, the session just left stays marked (and in view),
  // so one sees where one was.
  const canSplit = panes.split
  const lastOpen = useListMemory((s) => s.lastOpen)
  useEffect(() => {
    if (selectedKey) useListMemory.setState({ lastOpen: selectedKey })
  }, [selectedKey])
  const markedKey = selectedKey ?? (canSplit ? undefined : lastOpen)
  const opened = useOpenedHere(
    listKey,
    selectedKey,
    visible.some((e) => e.key === selectedKey),
  )
  const kept = keptEntries(entries, visible, opened, query)

  const places = belongingsOf(entries) // where each belongs among every known session, not only those shown
  const knownChips = chipGroupsKnown ? chipGroups : null
  const shownSearch = withoutDeletedChip(at.search, knownChips)
  const everything = query.group === 'project' && !narrowsChip(shownSearch) // what a chosen tab makes it show
  const openEntry = open && entries.find((e) => tabKeyOf(e) === tabKey(open.params.daemonId, open.params.sessionId))
  useKeepLookedAt(openEntry, search.chip, knownChips, places)
  useNotificationStart(open?.params, search, entries, knownChips)
  const follow = useListFollow((s) => everything && at.open !== undefined && s.to === tabKey(at.open.daemonId, at.open.sessionId))
  if (!daemons.length) return <Onboarding />

  // Side chats sit under the session they were asked beside, folded (one that needs you stays out);
  // forks are listed under the session they were forked from.
  const { shown: unfolded, sideChats } = foldSideChats(visible)
  const { shown, forks } = foldForks(unfolded)
  const groups = [...groupEntries(shown, query.group, projectOrder, places, tabbed), ...keptGroups(kept)]
  const count = visible.filter((e) => !isAssistant(e.session)).length
  const { title, short, within } = queryTitle(query)
  const counted = `${count} session${count === 1 ? '' : 's'}`

  // Over the session; with one pane at a time, over whichever shows, so that a tab is always one tap away.
  const bar = { entries, tabs, order, ids, open: open?.params, loading }
  const tabBar = tabsShown ? <SessionTabBar {...bar} onChoose={chooseTab} /> : null

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {canSplit ? null : tabBar}
      <div ref={splitContainer} className="flex min-h-0 min-w-0 flex-1">
        <Drawer
          drawer={asDrawer}
          open={drawerOpen}
          onOpenChange={setDrawer}
          onPull={setPull}
          beside={dockedList && Boolean(open)}
          wide={withSidebar}
          label="Sessions"
        >
          {withSidebar ? (
            <div ref={setSidebarSlot} className={`${look.bar.side} flex w-56 shrink-0 flex-col pt-[env(safe-area-inset-top)]`} />
          ) : null}
          {/* Beside a session: the list's own widths. In its drawer: the rest of the drawer's width (a 20rem list
            left an empty strip in it between md and xl, as on a car's screen). */}
          <Pane
            ref={listPane}
            ruled
            className={asDrawer ? 'flex min-w-0 flex-1 pt-[env(safe-area-inset-top)]' : 'relative flex w-full md:w-80 md:shrink-0 xl:w-96'}
            style={dockedList ? paneStyle(listWidth, MAIN_MIN_WIDTH) : undefined}
            aria-label="Sessions"
            data-component="session list"
          >
            {/* In a shut drawer (a phone, a session open): drawn after what shows, shown once the drawer is wanted. */}
            <DrawerContent>
              {phoneStrip ? <SessionTabBar {...bar} onChoose={chooseInList} /> : null}
              <PaneHeader
                // One panel-left, never the layout switch (the sidebar it opens has that at its top-left): the row's
                // icon buttons are all one `HeaderButton` of the pointer's size, one gap apart.
                leading={panes.sidebarAlone ? <ShowPanes list={false} daemons={false} /> : sidebarOver ? <ShowSidebarOver /> : null}
                title={
                  <h1 className="truncate" title={title}>
                    {short ?? title}
                  </h1>
                }
                subtitle={loading ? <Skeleton className="w-20" /> : within ? `${within} · ${counted}` : counted}
                actions={
                  <>
                    {/* Where the sidebar is not docked, its Todo and Daemons one tap away (each with its own mark). */}
                    {panes.sidebarDocked ? null : <HeaderLinks />}
                    <ListMenu query={query} unread={visible.filter((e) => e.session.unread)} size={controlSize} />
                    {/* The one place to start a session, on every layout (the sidebar is often hidden). */}
                    <NewSessionButton entries={entries} query={query} size={controlSize} />
                  </>
                }
              >
                {/* Where the page's one plan-usage chip is the list's (`panes.readingIn`: the sidebar not docked, the list
                  shown, or in a phone's drawer), beside the search: the title row has no room to spare for it at every width. */}
                {panes.readingIn !== 'list' ? (
                  <SearchField search={at.search} />
                ) : (
                  <div className="flex items-center gap-2">
                    <div className="min-w-0 flex-1">
                      <SearchField search={at.search} />
                    </div>
                    <PlanUsageChip density="compact" />
                  </div>
                )}
                <ListChips query={query} search={search} facets={facets} className="lg:hidden" />
                <ProjectChips
                  query={query}
                  search={search}
                  shown={at.search}
                  entries={entries}
                  groups={chipGroups}
                  loading={!chipGroupsKnown}
                  ready={chipGroupsAnswered}
                  onChoose={chooseChip}
                />
                <ScopeChip query={query} search={search} />
                <ListAside chips={knownChips} search={shownSearch} shown={everything} />
              </PaneHeader>
              <PaneBody ref={listRef}>
                <DaemonAlerts daemons={daemons} />
                <FirstVisitPrompt />
                <InterruptedBanner entries={entries} />
                {query.view === 'archived' ? <ArchiveTools entries={visible} /> : null}
                <ExpiredLogins />
                {groups.length ? (
                  <SessionList
                    groups={groups}
                    held={{ sideChats, forks }}
                    follow={follow}
                    memory={listKey}
                    settling={settling}
                    ordering={
                      query.group === 'project'
                        ? {
                            stored: hubsOrder,
                            save: (projects, failed) => saveOrder.mutate(projects, { onError: failed }),
                            ready: orderAnswered,
                          }
                        : undefined
                    }
                    selectedKey={markedKey}
                    foldScope={query.view === 'archived' ? `archived:${query.group}` : query.group}
                    foldedFirst={query.view === 'archived'}
                    unfolded={Boolean(query.q?.trim())}
                    context={{
                      hideDevice: Boolean(query.device),
                      hideFolder: Boolean(query.folder),
                      hideSource: Boolean(query.source),
                      showAccount: facets.accounts.length > 0 && !query.account,
                      places,
                      folders: folderSplitsOf(entries, places),
                      replace: asDrawer, // picked in the drawer: in place of the page it opened on (Back closed it)
                    }}
                    extra={({ daemon, session }, { replace }, refused) => {
                      const prompt = promptOf(session)
                      if (!prompt && !refused) return null
                      const block = <RowAnswer daemonId={daemon.id} sessionId={session.id} pending={prompt} replace={replace} />
                      return { title: prompt && offersApprove(prompt) ? rowTitle(prompt, runtimeLabel(session)) : null, block }
                    }}
                  />
                ) : loading ? (
                  <Loading label="Loading sessions…">
                    <ListSkeleton />
                  </Loading>
                ) : (
                  <div className="p-4">
                    {query.q ? (
                      <EmptyState icon={<SearchX />} title={`No sessions match “${query.q}”`} />
                    ) : query.view === 'needs' ? (
                      <EmptyState icon={<BellOff />} title="Nothing needs you right now" />
                    ) : query.view === 'unread' ? (
                      <EmptyState icon={<CheckCheck />} title="All caught up" />
                    ) : query.view === 'hidden' ? (
                      <EmptyState icon={<EyeOff />} title="Nothing hidden">
                        Swipe a session right, or use its menu, to hide it.
                      </EmptyState>
                    ) : query.view === 'interrupted' ? (
                      <EmptyState icon={<RotateCcw />} title="Nothing interrupted">
                        Sessions a restart cut short wait here to be started again.
                      </EmptyState>
                    ) : query.view === 'archived' ? (
                      <EmptyState icon={<Archive />} title="Nothing archived">
                        Archiving a session ends it and keeps its conversation here.
                      </EmptyState>
                    ) : (
                      <EmptyState title="No sessions here" />
                    )}
                  </div>
                )}
              </PaneBody>
            </DrawerContent>
            {dockedList ? (
              <ResizeHandle
                target={listPane}
                container={splitContainer}
                label="Resize session list"
                min={LIST_WIDTH_MIN}
                max={LIST_WIDTH_MAX}
                reserve={MAIN_MIN_WIDTH}
                value={listWidth}
                onCommit={setListWidth}
                onReset={() => setListWidth(null)}
              />
            ) : null}
          </Pane>
        </Drawer>
        <div className={cn('min-h-0 min-w-0 flex-1 flex-col', open ? 'flex' : 'hidden md:flex')}>
          {canSplit ? tabBar : null}
          <div ref={openPage} className="flex min-h-0 min-w-0 flex-1">
            <Outlet />
          </div>
          {swipes ? (
            <TitleSwipe
              page={openPage}
              ids={ids}
              nameOf={(key) => pinned.get(key)?.session.name ?? entries.find((e) => tabKeyOf(e) === key)?.session.name ?? ''}
              open={open && tabKey(open.params.daemonId, open.params.sessionId)}
              onChoose={(key) => chooseTab(key, { replace: true })} // in place of the page shown
            />
          ) : null}
        </div>
      </div>
    </div>
  )
}
