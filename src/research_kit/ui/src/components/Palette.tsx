import { useEffect, useRef, useState } from "react";
import { Proposals, useMarked } from "@/components/Proposals";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { advanced, idHint, searchPlaceholder, type Entry } from "@/lib/ledger";
import { useProposals } from "@/lib/search";
import { SearchIcon } from "lucide-react";

// Cmd-K / Ctrl-K: the header field's proposals in a dialog, over the whole ledger
export function Palette({
  entries,
  idOnly,
  exact,
  onOpen,
  advancedRow,
}: {
  entries: Entry[];
  idOnly: boolean; // "Match ids only" of the panel "More filters"
  exact: boolean; // its "whole ids" (id mode only)
  onOpen: (id: string, text: string) => void; // `text`: what was typed (T-563)
  // T-559: the last row for a typed text; undefined: none (notes and inbox tabs)
  advancedRow?: (text: string) => { label: string; open: () => void };
}) {
  const [show, setShow] = useState(false);
  // the closing dialog would take the focus back, and so shut the panel it has opened
  const toPanel = useRef(false);
  const [input, setInput] = useState("");

  useEffect(() => {
    const on = (ev: KeyboardEvent): void => {
      if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        setInput("");
        setShow((s) => !s);
      }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  const found = useProposals(entries, input, idOnly, exact, show);
  const typed = input.trim() !== "";
  const row = typed ? advancedRow?.(input) : undefined;
  const list = useMarked(
    "palette",
    found,
    input,
    0,
    (id) => {
      onOpen(id, input);
      setShow(false);
    },
    row && {
      label: row.label,
      open: () => {
        toPanel.current = !advanced(input).field; // only then the panel opens
        row.open();
        setShow(false);
      },
    },
  );
  return (
    <Dialog open={show} onOpenChange={setShow}>
      <DialogContent
        className="top-1/4 translate-y-0 gap-1 p-1 sm:max-w-xl"
        showCloseButton={false}
        onCloseAutoFocus={(ev) => {
          if (toPanel.current) ev.preventDefault();
          toPanel.current = false;
        }}
      >
        <DialogTitle className="sr-only">Search</DialogTitle>
        <DialogDescription className="sr-only">Find an entry</DialogDescription>
        <InputGroup>
          <InputGroupAddon>
            <SearchIcon />
          </InputGroupAddon>
          <InputGroupInput
            role="combobox"
            aria-label="search"
            aria-autocomplete="list"
            aria-expanded={typed}
            aria-controls={typed ? list.id : undefined}
            aria-activedescendant={list.active}
            placeholder={searchPlaceholder(idOnly, exact)}
            value={input}
            onChange={(ev) => setInput(ev.target.value)}
            onKeyDown={list.onKeyDown}
          />
        </InputGroup>
        {idOnly && <div className="px-2 py-1 text-xs text-muted-foreground">id mode: {idHint(exact)}</div>}
        {typed && <Proposals found={found} list={list} className="max-h-[60vh] overflow-y-auto" />}
      </DialogContent>
    </Dialog>
  );
}
