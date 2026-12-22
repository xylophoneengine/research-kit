import { useEffect, useState } from "react";
import { Proposals, useMarked } from "@/components/Proposals";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { idHint, searchPlaceholder, type Entry } from "@/lib/ledger";
import { useProposals } from "@/lib/search";
import { SearchIcon } from "lucide-react";

// Cmd-K / Ctrl-K: the header field's proposals in a dialog, over the whole ledger
export function Palette({
  entries,
  idOnly,
  exact,
  onOpen,
}: {
  entries: Entry[];
  idOnly: boolean; // the header's id toggle
  exact: boolean; // the header's exact toggle (id mode only)
  onOpen: (id: string) => void;
}) {
  const [show, setShow] = useState(false);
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
  const list = useMarked("palette", found, input, 0, (id) => {
    onOpen(id);
    setShow(false);
  });
  const typed = input.trim() !== "";
  return (
    <Dialog open={show} onOpenChange={setShow}>
      <DialogContent className="top-1/4 translate-y-0 gap-1 p-1 sm:max-w-xl" showCloseButton={false}>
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
