import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { SortMenu } from "@/components/SortMenu";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Board } from "@/components/Board";
import { EntryIndex } from "@/components/IdLink";
import { EntryDetail } from "@/components/EntryDetail";
import { EntryTable } from "@/components/EntryTable";
import { Filters, InboxFilters, NoteFilters } from "@/components/Filters";
import { Overview } from "@/components/Overview";
import { Palette } from "@/components/Palette";
import { Proposals, useMarked } from "@/components/Proposals";
import { Split } from "@/components/Split";
import { Trace, TraceOverlay } from "@/components/Trace";
import { Log } from "@/components/timeline/Log";
import { Storyline } from "@/components/timeline/Storyline";
import {
  advanced,
  byId,
  enterHit,
  filtered,
  ID_ONLY,
  itemRows,
  keptSelection,
  labelIndex,
  neighbour,
  NEW_SEARCH,
  NO_FILTERS,
  NONE,
  noteRows,
  notesTarget,
  paneBelow,
  projectName,
  searchOrders,
  searchPlaceholder,
  shownStatus,
  stageCodes,
  TABS,
  visible,
  type Route,
  type Tab,
} from "@/lib/ledger";
import { useMatched, useProposals } from "@/lib/search";
import { ArrowLeftIcon, ArrowRightIcon, MoonIcon, RefreshCwIcon, SearchIcon, SunIcon, XIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { applyTheme, initialTheme, storeTheme, type Theme } from "@/theme";
import { useLedger, useLive, useNotes } from "@/useLedger";
import { InboxTab, ItemDetail, NoteDetail, NoteGroupsTab, NotesTab } from "@/components/Notes";
import { useRoute } from "@/useRoute";
import { nearest, useTrail, type Place } from "@/useTrail";

const CORNER = "px-1 text-muted-foreground hover:text-foreground";
type Arrow = { id: string; go: () => void };

// off without `to`, but it keeps the focus, as the trace button does
function ArrowButton({ word, to }: { word: "back" | "forward"; to?: Arrow }) {
  const label = to ? `${word} to ${to.id}` : word;
  const Icon = word === "back" ? ArrowLeftIcon : ArrowRightIcon;
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-disabled={!to}
      className={CORNER + " flex h-5 items-center aria-disabled:opacity-50 aria-disabled:hover:text-muted-foreground"}
      onClick={to?.go}
    >
      <Icon className="size-4" />
    </button>
  );
}

// top right of the detail pane: the arrows (D-713), then the x. The pane's first line keeps
// clear of them (`pr-16`)
function CloseDetail({ back, forward, onClick }: { back?: Arrow; forward?: Arrow; onClick: () => void }) {
  return (
    <div className="absolute right-2 top-2 z-10 flex items-center">
      <ArrowButton word="back" to={back} />
      <ArrowButton word="forward" to={forward} />
      <button type="button" aria-label="close detail" title="close" className={CORNER} onClick={onClick}>
        {"\u2715"}
      </button>
    </div>
  );
}

const FIND_HINT = "search (/)"; // names the key

// what stands for the search field where the header has no room for it (T-808). A text in the
// field narrows the list, so the button says it and the x takes it away without opening the field.
// Tab goes to the field itself, which opens: the button needs no stop of its own
function ShrunkSearch({ text, icon, onOpen, onClear }: {
  text: string; icon: RefObject<HTMLButtonElement | null>; onOpen: () => void; onClear: () => void;
}) {
  const label = text ? `search: ${text}` : "open search";
  const hint = text ? `${label} (/)` : FIND_HINT;
  return (
    <>
      <Button
        ref={icon}
        className="aria-pressed:border-ring aria-pressed:bg-muted @min-[10rem]:hidden dark:aria-pressed:bg-input"
        variant="outline"
        size="sm"
        tabIndex={-1}
        aria-label={label}
        title={hint}
        aria-pressed={text ? true : undefined}
        onClick={onOpen}
      >
        <SearchIcon />
      </Button>
      {text && (
        <Button
          className="@min-[10rem]:hidden"
          variant="ghost"
          size="icon-xs"
          aria-label="clear search"
          title="clear search"
          onClick={onClear}
        >
          <XIcon />
        </Button>
      )}
    </>
  );
}

// Cmd+F on a Mac, where Ctrl+F moves the cursor in a text; Ctrl+F elsewhere
const isFind = (ev: KeyboardEvent): boolean => {
  const mac = /^(Mac|iP)/.test(navigator.platform);
  return ev.key.toLowerCase() === "f" && !ev.shiftKey && !ev.altKey && ev.metaKey === mac && ev.ctrlKey !== mac;
};

// `/`, for a browser that keeps Cmd+F to itself (D-762). The sign, not the place on the keyboard:
// many layouts need Shift for it. Where a text is typed it is a letter
const isSlash = (ev: KeyboardEvent): boolean =>
  ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey &&
  !(ev.target instanceof Element && ev.target.closest("input, textarea, select, [contenteditable]"));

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

  // Esc closes the detail pane, unless a dialog (palette) is open and takes the key itself
  useEffect(() => {
    const onKey = (ev: KeyboardEvent): void => {
      // defaultPrevented: a dialog took it and may be gone already (the trace layer)
      if (ev.key === "Escape" && !ev.defaultPrevented && !document.querySelector('[role="dialog"]')) patch({ e: null });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [patch]);

  // The trace layer. Opened from the page it is one history step, marked so: x, Esc and Back
  // lead back. Loaded with it (reload, a copied address) there may be nothing to go back to.
  const wasTrace = useRef(route.trace);
  useEffect(() => {
    if (route.trace && !wasTrace.current) history.replaceState({ over: true }, "");
    wasTrace.current = route.trace;
  }, [route.trace]);
  const closeTrace = (): void => {
    if (history.state?.over) history.back();
    else patch({ trace: "", te: null });
  };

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
  const ids = useMemo(() => new Set(ledger?.entries.map((e) => e.id)), [ledger]);
  // T-193: the notes and inbox tabs' rows, and the note or item the pane shows there
  const nRows = useMemo(() => noteRows(notes?.notes ?? [], index.entries, route), [notes, index, route]);
  const iRows = useMemo(() => itemRows(notes?.inbox ?? [], route), [notes, route]);
  const note = route.tab === "notes" ? notes?.notes.find((n) => n.id === route.e) : undefined;
  const item = route.tab === "inbox" ? notes?.inbox.find((x) => x.id === route.e) : undefined;
  const ownTab = route.tab === "notes" || route.tab === "inbox";
  // the trace layer's trail starts anew with the layer
  const layer = useTrail(route.te, route.trace, !route.trace);
  // an entry that left the ledger cannot be shown, nor its chart; a commit or a file is no entry
  const lost = (id: string): boolean => ID_ONLY.test(id) && !ids.has(id);
  const toPage = (p: Place): Partial<Route> | null =>
    !keptSelection(route.tab, p.e, notes, ids) || lost(p.root)
      ? null
      : { e: p.e, ...(route.tab === "trace" && p.root ? { root: p.root } : {}) };
  const toLayer = (p: Place): Partial<Route> | null =>
    !ids.has(p.e) || lost(p.root) ? null : { te: p.e, trace: p.root };
  // on the page an arrow is a step of the browser, as a click is; in the layer it is none, so
  // that the browser's Back closes it at once
  const arrow = (pane: ReturnType<typeof useTrail>, by: -1 | 1): Arrow | undefined => {
    const onPage = pane === page;
    const n = nearest(pane.trail, by, onPage ? toPage : toLayer, route);
    if (!n) return undefined;
    return { id: n.id, go: () => { pane.move(n.at); (onPage ? push : patch)(n.go); } };
  };
  // the tables: Up / Down pass over rows, which share one place in the trail
  const onStep = (id: string): void => {
    page.step({ e: id, root: "" });
    patch({ e: id });
  };
  const walk = { selected: route.e, onSelect: select, onStep };
  // T-554: proposals under the search field while it has the focus and holds text; Esc and
  // Enter shut them until the next key typed. Notes and inbox: the field searches those only.
  const [focused, setFocused] = useState(false);
  const [shut, setShut] = useState(false);
  const proposing = !!ledger && !ownTab && focused && !shut && route.q.trim() !== "";
  // T-563: looked up once, for the proposals and for what the views behind the field show
  const found = useProposals(ledger?.entries ?? [], route.q, route.idOnly, route.exact, !!ledger && !ownTab);
  const matched = useMatched(ledger, route, !whole && !ownTab);
  const rows = useMemo(
    () => (ledger ? visible(ledger, route, found.order, matched.found) : []),
    [ledger, route, found.order, matched.found],
  );
  const field = useRef<HTMLInputElement>(null);
  const icon = useRef<HTMLButtonElement>(null);
  const toField = (): void => {
    field.current?.focus(); // the focus alone opens a shrunk field (CSS, below)
    field.current?.select();
  };
  useEffect(() => {
    const onKey = (ev: KeyboardEvent): void => {
      const inField = document.activeElement === field.current;
      // a key held a little long, whose first press led here, is neither a letter nor a second press
      const held = inField && ev.repeat && ev.key === "/";
      if (!(isFind(ev) || isSlash(ev) || held) || ev.defaultPrevented) return;
      if (document.querySelector('[role="dialog"], [role="menu"]')) return; // these keep the focus
      if (inField && !ev.repeat) return; // Cmd+F once more: the browser's own search
      ev.preventDefault();
      if (!held) toField(); // held while typing a path: it must not mark what is typed
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // a text typed into the empty field is a new search: the exact fields are emptied with it
  const search = (q: string): Partial<Route> =>
    ownTab || route.q.trim() || !q.trim() ? { q } : { q, ...NEW_SEARCH };
  // T-559: the panel "More filters", and the proposals' last row: it goes to the list and
  // opens the panel; a text with the form of a hash or of a path goes into its field instead,
  // and the panel stays shut (it would lie over the result; the chip says what is in use)
  const [more, setMore] = useState(false);
  useEffect(() => {
    if (whole || ownTab) setMore(false); // its row is away: it must not come back open
  }, [whole, ownTab]);
  // `anew`: from Ctrl/Cmd-K, whose text replaces the whole search, the exact fields too
  const advancedRow = (text: string, anew = false): { label: string; open: () => void } => {
    const a = advanced(text);
    return {
      label: a.field ? `Advanced search: ${a.field} ${a.text}` : "Advanced search",
      open: () => {
        const set = a.field ? { q: "", [a.field]: a.text } : search(text);
        patch({ tab: "list", trace: "", te: null, ...(anew ? NEW_SEARCH : {}), ...set });
        setShut(true);
        setMore(!a.field);
      },
    };
  };
  const proposals = useMarked(
    "proposals",
    found,
    route.q,
    -1,
    (id) => {
      setShut(true);
      select(id);
    },
    route.q.trim() ? advancedRow(route.q) : undefined,
  );
  const onSearchKey = (ev: React.KeyboardEvent): void => {
    if (proposing && proposals.onKeyDown(ev)) return;
    if (ev.key === "Enter") {
      setShut(true); // what Enter does without a mark is to be seen, not covered
      onEnter();
    } else if (proposing && ev.key === "Escape") {
      ev.preventDefault(); // the detail pane stays
      setShut(true);
    } else if (ev.key === "ArrowDown") setShut(false);
  };
  // Esc in the field or on its x, once the proposals are shut: it only leaves the field, the next
  // one closes the detail pane. Beside a wide field the icon is hidden and takes no focus
  const onLeaveKey = (ev: React.KeyboardEvent<HTMLElement>): void => {
    if (ev.key !== "Escape" || ev.defaultPrevented) return;
    ev.preventDefault();
    if (ev.target instanceof HTMLElement) ev.target.blur();
    icon.current?.focus();
  };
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
        {/* The place of the search takes what the name leaves (flex-1), whatever is in it, so that
            nothing moves when the field opens or gets a text. Under 10rem the icon stands for the
            field (`search-field` in index.css); from 60rem on a long name gives way to it. From 44
            to 53rem it stays the icon: the room that the sort button gave up is the name's */}
        <div className="@container relative flex h-8 min-w-16 max-w-xs flex-1 items-center gap-1 focus-within:z-50 min-[44rem]:max-[53rem]:max-w-16 min-[60rem]:min-w-40">
          <div className="search-field rounded-lg bg-background" onKeyDown={onLeaveKey}>
          <InputGroup>
            <InputGroupAddon>
              <SearchIcon />
            </InputGroupAddon>
            <InputGroupInput
              ref={field}
              {...(!ownTab && {
                role: "combobox",
                "aria-autocomplete": "list" as const,
                "aria-expanded": proposing,
                "aria-controls": proposing ? proposals.id : undefined,
                "aria-activedescendant": proposing ? proposals.active : undefined,
              })}
              placeholder={searchPlaceholder(route.idOnly, route.exact)}
              title={FIND_HINT}
              aria-keyshortcuts="/"
              value={route.q}
              onChange={(ev) => {
                setShut(false);
                patch(search(ev.target.value));
              }}
              onFocus={() => setFocused(true)}
              onBlur={() => setFocused(false)}
              onKeyDown={onSearchKey}
            />
            {!route.q && (
              <InputGroupAddon align="inline-end" aria-hidden>
                <kbd className="rounded border px-1 font-mono text-xs">/</kbd>
              </InputGroupAddon>
            )}
            {route.q && (
              <InputGroupAddon align="inline-end">
                <InputGroupButton
                  size="icon-xs"
                  aria-label="clear search"
                  title="clear search"
                  onMouseDown={(ev) => ev.preventDefault()} // the focus stays in the field
                  onClick={() => {
                    patch({ q: "" });
                    field.current?.focus();
                  }}
                >
                  <XIcon />
                </InputGroupButton>
              </InputGroupAddon>
            )}
          </InputGroup>
          </div>
          <ShrunkSearch
            text={route.q}
            icon={icon}
            onOpen={toField}
            onClear={() => {
              patch({ q: "" });
              icon.current?.focus(); // the x goes, the focus must not go with it
            }}
          />
          {proposing && (
            <Proposals
              found={found}
              list={proposals}
              // over the page, wider than the field, with the dropdown menus' look
              className="absolute top-full left-0 z-50 mt-1 max-h-[70vh] w-[36rem] max-w-[calc(70vw-2rem)] overflow-y-auto rounded-lg bg-popover p-1 text-popover-foreground shadow-md ring-1 ring-foreground/10"
            />
          )}
        </div>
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
            onValueChange={(v) => patch({ tab: v as Tab, e: keptSelection(v as Tab, route.e, notes, ids) })}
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
      {ledger && (
        <Palette
          entries={ledger.entries}
          idOnly={route.idOnly}
          exact={route.exact}
          onOpen={(id, text) => {
            if (!ownTab) {
              patch({ q: text, ...NEW_SEARCH });
              setShut(true);
            }
            if (route.trace) patch({ te: id });
            else select(id);
          }}
          advancedRow={ownTab ? undefined : (text) => advancedRow(text, true)}
        />
      )}
      {ledger && route.trace && (
        <TraceOverlay
          root={route.trace}
          selected={route.te}
          ledger={ledger}
          ids={ids}
          patch={patch}
          onClose={closeTrace}
          pane={
            route.te ? (
              <div className="relative">
                <CloseDetail
                  back={arrow(layer, -1)}
                  forward={arrow(layer, 1)}
                  onClick={() => patch({ te: null })}
                />
                <EntryDetail
                  key={route.te}
                  ledger={ledger}
                  id={route.te}
                  notes={notes}
                  notesError={notesError}
                  onNotes={setNotes}
                  onFile={(file) => patch({ trace: file, te: null })}
                />
              </div>
            ) : null
          }
        />
      )}
      {error && (
        <div role="alert" className="bg-destructive/10 px-3 py-2 text-destructive">
          {error}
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
                {route.tab === "overview" &&<Overview ledger={ledger} ids={ids} />}
                {route.tab === "trace" && (
                  <Trace key={route.root} root={route.root} selected={route.e} ledger={ledger} ids={ids} />
                )}
                {route.tab === "list" && (
                  <>
                    <div className="px-3 py-1 text-xs text-muted-foreground">
                      {rows.length} of {ledger.entries.length} entries
                      {rows.length > 0 && matched.searching && <span role="status"> searching...</span>}
                    </div>
                    <EntryTable
                      entries={rows}
                      searched={searchOrders(route)}
                      sort={route.sort}
                      desc={route.desc}
                      onSort={(sort, desc) => patch({ sort, desc })}
                      selected={route.e}
                      onSelect={select}
                      onStep={onStep}
                    />
                    {rows.length === 0 && matched.searching && (
                      <p role="status" className="p-4 text-center text-muted-foreground">searching...</p>
                    )}
                    {rows.length === 0 && !matched.searching && filtered(route) && (
                      <div data-none className="flex items-center justify-center gap-2 p-4 text-muted-foreground">
                        no entry fits these filters
                        <Button variant="outline" size="sm" onClick={() => patch(NO_FILTERS)}>
                          clear
                        </Button>
                      </div>
                    )}
                  </>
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
                    ledgerIds={ids}
                    selected={route.e}
                    onSelect={select}
                    sort={route.sort}
                    desc={route.desc}
                    queue={ledger.plan?.queue}
                    forecast={ledger.plan?.forecast}
                  />
                )}
                {route.tab === "timeline" && (
                  <Log ledger={ledger} entries={rows} ledgerIds={ids} />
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
                <div className="relative">
                  <CloseDetail
                    back={arrow(page, -1)}
                    forward={arrow(page, 1)}
                    onClick={() => patch({ e: null })}
                  />
                  {/* the notes and inbox tabs show their own note or item; a link in it opens the entry here */}
                  {note ? (
                    <NoteDetail
                      key={note.id}
                      n={note}
                      entries={index.entries}
                      ids={ids}
                      onNotes={setNotes}
                      // crit3 m10: a removed note leaves the rows: the pane moves on, no "no such note"
                      // by the table's own order only while the table is up (else the ref is stale, DB-198)
                      onRemoved={() =>
                        patch({ e: neighbour(tableUp ? shownNotes.current.map((id) => ({ id })) : nRows, note.id) })
                      }
                    />
                  ) : item ? (
                    <ItemDetail key={item.id} it={item} ids={ids} onNotes={setNotes} />
                  ) : ownTab && !ids.has(route.e) ? (
                    // not loaded yet, or gone (a removed note): say so, not "no such entry"
                    notes && <p className="p-4 text-sm">no such {route.tab === "notes" ? "note" : "item"}: {route.e}</p>
                  ) : (
                    <EntryDetail
                      key={route.e}
                      ledger={ledger}
                      id={route.e}
                      onSettled={onSettled}
                      notes={notes}
                      notesError={notesError}
                      onNotes={setNotes}
                      // the list of every entry that touched the file: all statuses, no other filter
                      onFile={(file) => patch({ ...NO_FILTERS, tab: "list", file, whole: file, status: [], q: "" })}
                    />
                  )}
                </div>
              ) : null
            }
          />
        </>
      )}
    </div>
    </EntryIndex.Provider>
  );
}
