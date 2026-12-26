import type { SortKey } from "@/lib/route";
import type { Entry } from "@/lib/types";
import { sortGroups, stageGroups } from "@/components/stages/groups";
import { Block } from "@/components/stages/Block";
import { useMemo } from "react";
import { Button } from "@/components/ui/button";
import { useStored } from "@/lib/stored";

// props of every timeline variant: `all` supplies the stages, `entries` is
// the filtered list the variants show
export type TimelineProps = {
  all: Entry[];
  entries: Entry[];
  selected: string | null; // the entry open in the detail pane
  onSelect: (id: string) => void;
  sort: SortKey; // the route sort: orders the items inside a stage group (storyline only)
  desc: boolean;
  queue: string[] | undefined; // the kit's plan.queue (a planned stage's place); undefined from an older kit
  forecast?: Record<string, string>; // the kit's plan.forecast: a planned stage's number, for the path order (B3)
};

const KEY = "rk-ui-timeline-zoom";

// card width and base font size (px) of the branches
const ZOOMS = [
  { w: 120, fs: 10 },
  { w: 150, fs: 11 },
  { w: 180, fs: 12 },
  { w: 220, fs: 13 },
  { w: 260, fs: 14 },
];

const DEFAULT_ZOOM = 2;

const readZoom = (v: unknown): number =>
  typeof v === "number" && Number.isInteger(v) && v >= 0 && v < ZOOMS.length ? v : DEFAULT_ZOOM;

// A vertical path of stage blocks; an open stage drops one branch of entry
// cards per type from the path. No time scale.
export function Storyline({ all, entries, selected, onSelect, sort, desc, queue, forecast }: TimelineProps) {
  const groups = useMemo(
    () => sortGroups(stageGroups(all, entries, forecast), sort, desc),
    [all, entries, sort, desc, forecast],
  );
  // key of the group that holds the selected entry (a stage holds itself)
  const selKey = useMemo(() => {
    const e = selected === null ? undefined : all.find((x) => x.id === selected);
    return e ? (e.type === "stage" ? e.id : e.stage) : null;
  }, [all, selected]);
  const [zoom, setZoom] = useStored(KEY, readZoom);
  const pick = (v: number): void => setZoom(Math.min(ZOOMS.length - 1, Math.max(0, v)));
  const z = ZOOMS[zoom];
  const style = { "--w": `${z.w}px`, "--fs": `${z.fs}px` } as React.CSSProperties;
  return (
    <div className="p-4" style={style}>
      <div className="mb-3 flex items-center justify-end gap-2 text-xs text-muted-foreground">
        card size
        <Button size="sm" variant="outline" aria-label="smaller cards" onClick={() => pick(zoom - 1)}>
          -
        </Button>
        <input
          type="range"
          aria-label="card size"
          className="w-32"
          min={0}
          max={ZOOMS.length - 1}
          step={1}
          value={zoom}
          onChange={(ev) => pick(Number(ev.target.value))}
        />
        <Button size="sm" variant="outline" aria-label="larger cards" onClick={() => pick(zoom + 1)}>
          +
        </Button>
      </div>
      {groups.length === 0 ? (
        <p className="text-xs text-muted-foreground">nothing to show</p>
      ) : (
        <div className="ml-2 border-l">
          {groups.map((g) => (
            <Block
              key={g.key}
              g={g}
              holds={g.key === selKey}
              selected={selected}
              sort={sort}
              desc={desc}
              queue={queue}
              onSelect={onSelect}
            />
          ))}
        </div>
      )}
    </div>
  );
}
