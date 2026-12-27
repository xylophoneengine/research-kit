import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Button } from "@/components/ui/button";
import { Proposals, useMarked } from "@/components/Proposals";
import { advanced, NEW_SEARCH, searchPlaceholder } from "@/lib/list";
import type { Route } from "@/lib/route";
import type { useProposals } from "@/lib/search";
import { SearchIcon, XIcon } from "lucide-react";
import { useEffect, useRef, useState, type RefObject } from "react";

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

// Cmd+F or Cmd+K on a Mac, where Ctrl+F and Ctrl+K edit a text; Ctrl elsewhere
const isFind = (ev: KeyboardEvent): boolean => {
  const mac = /^(Mac|iP)/.test(navigator.platform);
  return ["f", "k"].includes(ev.key.toLowerCase()) && !ev.shiftKey && !ev.altKey && ev.metaKey === mac && ev.ctrlKey !== mac;
};

// `/`, for a browser that keeps Cmd+F to itself (D-762). The sign, not the place on the keyboard:
// many layouts need Shift for it. Where a text is typed it is a letter
const isSlash = (ev: KeyboardEvent): boolean =>
  ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey &&
  !(ev.target instanceof Element && ev.target.closest("input, textarea, select, [contenteditable]"));

// The search field of the header with its keys and proposals. `found`: looked up in App, once,
// for this and for the views behind the field (T-563); `ready`: the ledger is there.
export function SearchField({
  route,
  patch,
  found,
  ready,
  onSelect,
  onEnter,
  onMore,
}: {
  route: Route;
  patch: (p: Partial<Route>) => void;
  found: ReturnType<typeof useProposals>;
  ready: boolean;
  onSelect: (id: string) => void;
  onEnter: () => void;
  onMore: (open: boolean) => void;
}) {
  const ownTab = route.tab === "notes" || route.tab === "inbox";
  // T-554: proposals under the search field while it has the focus and holds text; Esc and
  // Enter shut them until the next key typed. Notes and inbox: the field searches those only.
  const [focused, setFocused] = useState(false);
  const [shut, setShut] = useState(false);
  const proposing = ready && !ownTab && focused && !shut && route.q.trim() !== "";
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
      // Cmd+F once more: the browser's own search
      if (inField && !ev.repeat && ev.key.toLowerCase() === "f") return;
      ev.preventDefault();
      if (!held) toField(); // held while typing a path: it must not mark what is typed
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  // a text typed into the empty field is a new search: the exact fields are emptied with it
  const search = (q: string): Partial<Route> =>
    ownTab || route.q.trim() || !q.trim() ? { q } : { q, ...NEW_SEARCH };
  // T-559: the proposals' last row goes to the list and opens the panel "More filters"; a text
  // with the form of a hash or of a path goes into its field instead, and the panel stays shut
  // (it would lie over the result; the chip says what is in use)
  const advancedRow = (text: string): { label: string; open: () => void } => {
    const a = advanced(text);
    return {
      label: a.field ? `Advanced search: ${a.field} ${a.text}` : "Advanced search",
      open: () => {
        const set = a.field ? { q: "", [a.field]: a.text } : search(text);
        patch({ tab: "list", trace: "", te: null, ...set });
        setShut(true);
        onMore(!a.field);
      },
    };
  };
  const proposals = useMarked(
    "proposals",
    found,
    route.q,
    (id) => {
      setShut(true);
      onSelect(id);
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
  return (
    /* The place of the search takes what the name leaves (flex-1), whatever is in it, so that
        nothing moves when the field opens or gets a text. Under 10rem the icon stands for the
        field (`search-field` in index.css); from 60rem on a long name gives way to it. From 44
        to 53rem it stays the icon: the room that the sort button gave up is the name's */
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
  );
}
