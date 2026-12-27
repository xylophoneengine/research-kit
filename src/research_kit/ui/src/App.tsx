import { Button } from "@/components/ui/button";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { SortMenu } from "@/components/SortMenu";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Board } from "@/components/board/Board";
import { EntryIndex } from "@/components/shared/IdLink";
import { arrowTo } from "@/components/CloseDetail";
import { DetailPane } from "@/components/DetailPane";
import { ListTab } from "@/components/list/ListTab";
import { SearchField } from "@/components/SearchField";
import { TraceLayer } from "@/components/TraceLayer";
import { Filters, InboxFilters, NoteFilters } from "@/components/Filters";
import { Overview } from "@/components/status/Overview";
import { Split } from "@/components/shared/Split";
import { Trace } from "@/components/trace/Trace";
import { Log } from "@/components/timeline/Log";
import { Storyline } from "@/components/stages/Storyline";
import { shownStatus } from "@/lib/entry";
import { byId, labelIndex, lost, stageCodes } from "@/lib/links";
import { NONE, visible } from "@/lib/list";
import { enterHit, itemRows, keptSelection, noteRows, notesTarget } from "@/lib/notes";
import { paneBelow, projectName, type Route, type Tab, TABS } from "@/lib/route";
import { useMatched, useProposals } from "@/lib/search";
import { MoonIcon, RefreshCwIcon, SunIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { applyTheme, initialTheme, storeTheme, type Theme } from "@/theme";
import { useLedger, useLive, useNotes } from "@/useLedger";
import { InboxTab, NoteGroupsTab, NotesTab } from "@/components/notes/Notes";
import { useRoute } from "@/useRoute";
import { useTrail, type Place } from "@/useTrail";

// a tab's word where it is not its name: the address and the code keep `overview` (D-727)
const TAB_WORD: Partial<Record<Tab, string>> = { overview: "status" };

export default function App() {
  const { ledger, error, reload } = useLedger();
  const { notes, error: notesError, reload: reloadNotes, set: setNotes } = useNotes();
  useLive(reload, reloadNotes); // B1: first load, then reload only what changed
  const { route, open, push, patch } = useRoute();
  // the arrows' trail of the page (D-713); `select`: a click or Enter that opens an entry, whose
  // place is kept, also that of the one on screen
  const page = useTrail(route.e, route.tab === "trace" ? route.root : "");
  const select = (id: string): void => {
    page.keep();
    open(id);
  };
  const [more, setMore] = useState(false); // the panel "More filters"
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const flip = (): void => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setTheme(next);
    applyTheme(next);
    storeTheme(next);
  };

  // the overview and a trace always show the whole of what they show: no filters
  const whole = route.tab === "overview" || route.tab === "trace";
  const onEnter = (): void => {
    // an exact note or item id on its tab (T-193), else an exact ledger id or label
    const hit = ledger && enterHit(route.tab, route.q, notes, ledger.entries);
    // no rows to narrow here: other words are looked up in the list
    if (!hit && whole && route.q.trim()) patch({ tab: "list" });
    if (!hit) return;
    if (ownTab) patch({ q: "" }); // T-563: everywhere else the text stays
    select(hit);
  };

  // tab title: whose ledger this is and on which port, once the payload is in
  const repo = ledger?.repo;
  useEffect(() => {
    if (!repo) return;
    document.title = `rk-ui · ${projectName(repo)}`;
  }, [repo]);

  // Esc closes the detail pane, unless a dialog is open and takes the key itself
  useEffect(() => {
    const onKey = (ev: KeyboardEvent): void => {
      // defaultPrevented: a dialog took it and may be gone already (the trace layer)
      if (ev.key === "Escape" && !ev.defaultPrevented && !document.querySelector('[role="dialog"]')) patch({ e: null });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [patch]);

  const index = useMemo(
    () => ({
      entries: ledger ? byId(ledger) : new Map(),
      codes: ledger ? stageCodes(ledger.entries) : new Map(),
      labels: ledger ? labelIndex(ledger.entries) : new Map(),
    }),
    [ledger],
  );
  // the tab -> the sort menu's tab (the log has its own newest / oldest switch, B11)
  const sortTab = route.tab === "list" || route.tab === "board" || route.tab === "stages" ? route.tab : null;
  // T-193: the notes and inbox tabs' rows, and the note or item the pane shows there
  const nRows = useMemo(() => noteRows(notes?.notes ?? [], index.entries, route), [notes, index, route]);
  const iRows = useMemo(() => itemRows(notes?.inbox ?? [], route), [notes, route]);
  const ownTab = route.tab === "notes" || route.tab === "inbox";
  // on the page an arrow is a step of the browser, as a click is (in the layer it is none, so
  // that the browser's Back closes it at once); an entry that left the ledger cannot be shown,
  // nor its chart
  const toPage = (p: Place): Partial<Route> | null =>
    !keptSelection(route.tab, p.e, notes, index.entries) || lost(p.root, index.entries)
      ? null
      : { e: p.e, ...(route.tab === "trace" && p.root ? { root: p.root } : {}) };
  // the tables: Up / Down pass over rows, which share one place in the trail
  const onStep = (id: string): void => {
    page.step({ e: id, root: "" });
    patch({ e: id });
  };
  const walk = { selected: route.e, onSelect: select, onStep };
  useEffect(() => {
    if (whole || ownTab) setMore(false); // its row is away: it must not come back open
  }, [whole, ownTab]);
  // T-563: looked up once, for the proposals and for what the views behind the field show
  const found = useProposals(ledger?.entries ?? [], route.q, route.idOnly, route.exact, !!ledger && !ownTab);
  const matched = useMatched(ledger, route, !whole && !ownTab);
  const rows = useMemo(
    () => (ledger ? visible(ledger, route, found.order, matched.found) : []),
    [ledger, route, found.order, matched.found],
  );
  // grouped by item: a group row (click or Up / Down) opens its entry at the Notes section;
  // only that row: a link followed inside the pane opens as anywhere else (blind10 5)
  const pendingNotes = useRef<string | null>(null);
  // the note ids as the notes table shows them (hand sort included), for the pane's step after a remove (DB-190)
  const shownNotes = useRef<string[]>([]);
  const tableUp = route.tab === "notes" && !route.group && !notesError; // the table shows rows (not its LoadError): it fills `shownNotes` (DB-210)
  const scrollNotes = (): void => document.querySelector("[data-notes]")?.scrollIntoView({ block: "start" });
  const atNotes =
    (go: (id: string) => void) =>
    (id: string): void => {
      if (id === route.e) return scrollNotes(); // already open: no route change to wait for
      pendingNotes.current = id;
      go(id);
    };
  // once the entry is loaded: what stands above the notes has its height then
  const onSettled = (): void => {
    if (!notesTarget(pendingNotes.current, route.e)) return;
    pendingNotes.current = null;
    scrollNotes();
  };
  return (
    <EntryIndex.Provider value={index}>
    <div className="flex h-screen flex-col text-sm">
      {/* one line as long as possible (T-808): first the search shrinks to its icon, below 53rem
          the sort button to its icons too, then the name is cut, and below 44rem the tabs get a
          second line. 53rem = 34 the tabs' box, 4 the icon and its x, 4.5 the two buttons, 4.5 gaps
          and edges, 6 a name of 12 letters. The tabs keep their place on every tab (T-803) */}
      <header className="flex items-center gap-3 border-b px-3 py-2 max-[44rem]:flex-wrap">
        <HoverCard openDelay={150} closeDelay={80}>
          <HoverCardTrigger asChild>
            <span className="min-w-0 max-w-[30%] truncate font-medium" tabIndex={0}>
              {repo ? projectName(repo) : ""}
              {repo && <span className="sr-only"> ({repo})</span>}
            </span>
          </HoverCardTrigger>
          {repo && (
            <HoverCardContent align="start" className="w-auto max-w-[90vw] font-mono text-xs break-all select-text">
              {repo}
            </HoverCardContent>
          )}
        </HoverCard>
        <SearchField
          route={route}
          patch={patch}
          found={found}
          ready={!!ledger}
          onSelect={select}
          onEnter={onEnter}
          onMore={setMore}
        />
        <Button
          variant="outline"
          size="sm"
          aria-label="reload"
          title="reload"
          onClick={() => {
            reload();
            reloadNotes();
          }}
        >
          <RefreshCwIcon />
        </Button>
        {/* what comes and goes (the sort button, the tab trace) stands behind the tabs. The width
            has room for all of it, so that the search and the name do not give way to it */}
        <div className="flex shrink-0 items-center gap-3 max-[44rem]:order-last max-[44rem]:w-full min-[44rem]:w-[27.5rem] min-[53rem]:w-[34rem]">
          <Tabs
            className="min-w-0 max-[30rem]:overflow-x-auto" // narrower than the tabs: they scroll, not the page
            value={route.tab}
            // crit3 m8: a note or item id does not follow to a tab that cannot show it
            onValueChange={(v) => patch({ tab: v as Tab, e: keptSelection(v as Tab, route.e, notes, index.entries) })}
          >
            <TabsList>
              {TABS.map((t) => (
                <TabsTrigger key={t} value={t}>
                  {TAB_WORD[t] ?? t}
                </TabsTrigger>
              ))}
              {route.tab === "trace" && <TabsTrigger value="trace">trace</TabsTrigger>}
            </TabsList>
          </Tabs>
          {sortTab && <SortMenu tab={sortTab} route={route} patch={patch} />}
        </div>
        <Button
          className="ml-auto"
          variant="outline"
          size="sm"
          aria-label={theme === "dark" ? "switch to light mode" : "switch to dark mode"}
          title={theme === "dark" ? "light mode" : "dark mode"}
          onClick={flip}
        >
          {theme === "dark" ? <SunIcon /> : <MoonIcon />}
        </Button>
      </header>
      <TraceLayer
        ledger={ledger}
        route={route}
        patch={patch}
        notes={notes}
        notesError={notesError}
        onNotes={setNotes}
      />
      {error && (
        <div role="alert" className="bg-destructive/10 px-3 py-2 text-destructive">
          {error}
        </div>
      )}
      {!!ledger?.trouble?.length && (
        <div role="alert" className="bg-destructive/10 px-3 py-2 text-destructive">
          {ledger.trouble.map((t) => (
            <p key={t}>{t}</p>
          ))}
          <p>rk doctor lists them all</p>
        </div>
      )}
      {ledger && (
        <>
          {!whole && (
            <div className="border-b px-3 py-2">
              {route.tab === "notes" ? (
                <NoteFilters notes={notes} entries={index.entries} route={route} patch={patch} />
              ) : route.tab === "inbox" ? (
                <InboxFilters route={route} patch={patch} />
              ) : (
                <Filters ledger={ledger} route={route} patch={patch} more={more} onMore={setMore} />
              )}
            </div>
          )}
          <Split
            vertical={paneBelow(route.tab)}
            left={
              <>
                {matched.error && (
                  <p role="alert" className="px-3 py-1 text-destructive">
                    could not search the texts and files: {matched.error}
                  </p>
                )}
                {route.tab === "overview" &&<Overview ledger={ledger} />}
                {route.tab === "trace" && (
                  <Trace key={route.root} root={route.root} selected={route.e} ledger={ledger} />
                )}
                {route.tab === "list" && (
                  <ListTab
                    ledger={ledger}
                    route={route}
                    patch={patch}
                    rows={rows}
                    searching={matched.searching}
                    onSelect={select}
                    onStep={onStep}
                  />
                )}
                {route.tab === "board" && (
                  <Board
                    entries={rows}
                    sort={route.sort}
                    desc={route.desc}
                    statusFilter={route.status}
                    forecast={ledger.plan?.forecast}
                    all={ledger.entries}
                    // the whole ledger, before the filters: the planned column stays put while filtering
                    planned={ledger.entries.filter((e) => shownStatus(e) === "planned").length}
                    selected={route.e}
                    onSelect={select}
                  />
                )}
                {route.tab === "stages" && (
                  <Storyline
                    all={ledger.entries}
                    entries={rows}
                    selected={route.e}
                    onSelect={select}
                    sort={route.sort}
                    desc={route.desc}
                    queue={ledger.plan?.queue}
                    forecast={ledger.plan?.forecast}
                  />
                )}
                {route.tab === "timeline" && (
                  <Log ledger={ledger} entries={rows} />
                )}
                {route.tab === "notes" &&
                  (route.group && !notesError ? (
                    <NoteGroupsTab
                      notes={nRows}
                      entries={index.entries}
                      types={ledger.types}
                      // `no item`: the plain list of the notes without a ledger link
                      onNone={() => patch({ group: false, link: [NONE], e: null })}
                      selected={route.e}
                      // the row on screen: atNotes only scrolls, so the place is kept here
                      onSelect={(id) => { page.keep(); atNotes(select)(id); }}
                      onStep={atNotes(onStep)}
                    />
                  ) : (
                    <NotesTab rows={nRows} total={notes?.notes.length ?? 0} error={notesError} shown={shownNotes} {...walk} />
                  ))}
                {route.tab === "inbox" && (
                  <InboxTab
                    repo={ledger.repo}
                    rows={iRows}
                    total={notes?.inbox.length ?? 0}
                    error={notesError}
                    onNotes={setNotes}
                    {...walk}
                  />
                )}
              </>
            }
            right={
              route.e ? (
                <DetailPane
                  ledger={ledger}
                  route={route}
                  e={route.e}
                  patch={patch}
                  back={arrowTo(page, -1, toPage, route, push)}
                  forward={arrowTo(page, 1, toPage, route, push)}
                  notes={notes}
                  notesError={notesError}
                  onNotes={setNotes}
                  rows={nRows}
                  shown={tableUp ? shownNotes : null}
                  onSettled={onSettled}
                />
              ) : null
            }
          />
        </>
      )}
    </div>
    </EntryIndex.Provider>
  );
}
