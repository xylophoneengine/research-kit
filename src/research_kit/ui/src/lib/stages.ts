// the stages: their number, their order, what stands under them
import { shownStatus } from "@/lib/entry";
import { num } from "@/lib/list";
import type { Entry } from "@/lib/types";

// A board card's stage chip and dimming: the stage of the entry (a stage card is its
// own), its id as the chip (`S-5`), its title for the chip's tooltip, whether it is
// planned (dashed chip) and whether it is planned or shelved (dimmed card). No stage
// (backlog): no chip, not dimmed.
export function cardStage(
  e: Entry,
  stages: Map<string, Entry>,
): { chip: string; stageTitle: string; planned: boolean; dim: boolean } {
  const st = e.type === "stage" ? e : stages.get(e.stage);
  if (!st) return { chip: "", stageTitle: "", planned: false, dim: false };
  const s = shownStatus(st);
  return { chip: st.id, stageTitle: st.title, planned: s === "planned", dim: s === "planned" || s === "shelved" };
}

// the kit's stage title form NN[letter]-<kind>-<topic> (ledger.STAGE_RE)
const STAGE_RE = /^[0-9]{2,}[a-z]?-[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$/;

// The number a stage shows (board chip, stage order): the kit's forecast string as sent
// (`~02`) for a planned stage ("" when `forecast` lacks it); else the code of its
// title as the core reads it (core/entry_types/naming.py `_is_called`): for an imported stage the title up
// to the first "-" ("2026-retro" -> "2026"), for a kit-made one the NN[letter] code
// when the title has the kit's stage form ("03b-paper-x" -> "03b"), else "".
export function stageNumber(e: Entry, forecast: Record<string, string> | undefined): string {
  if (e.status === "planned") return forecast?.[e.id] ?? "";
  if (e.extra.imported === true) return e.title.split("-", 1)[0];
  return STAGE_RE.test(e.title) ? (stageCodeOf(e.title) ?? "") : "";
}

// Stages by number (the "~" ignored): NN, then letter (none before b); `dir` -1
// reverses that. Stages without a number come last, by id number in the same
// direction. Ties by id number. Does not change its input.
export function orderStages(
  stages: Entry[],
  forecast: Record<string, string> | undefined,
  dir: 1 | -1,
): Entry[] {
  const key = (e: Entry): [number, string] | null => {
    const m = /^~?(\d+)([a-z]?)$/.exec(stageNumber(e, forecast));
    return m ? [Number(m[1]), m[2]] : null;
  };
  return stages
    .map((e) => ({ e, k: key(e) }))
    .sort((a, b) => {
      if (a.k && b.k) {
        const c = a.k[0] - b.k[0] || (a.k[1] < b.k[1] ? -1 : a.k[1] > b.k[1] ? 1 : 0);
        if (c) return c * dir;
      } else if (a.k || b.k) {
        return a.k ? -1 : 1;
      }
      return (num(a.e.id) - num(b.e.id)) * dir;
    })
    .map((x) => x.e);
}

// A board column's entries with the stages grouped: the stage entries in no. order
// (orderStages, lowest first), each followed directly by the entries of that stage in
// the incoming order (the caller's sort); entries whose stage card is not in `es` come
// last in their order.
export function underStages(es: Entry[], forecast: Record<string, string> | undefined): Entry[] {
  const stages = orderStages(es.filter((e) => e.type === "stage"), forecast, 1);
  const rest = es.filter((e) => e.type !== "stage");
  const own = (s: Entry): Entry[] => rest.filter((e) => e.stage === s.id);
  const placed = new Set(stages.flatMap(own));
  return [...stages.flatMap((s) => [s, ...own(s)]), ...rest.filter((e) => !placed.has(e))];
}

// A stage's code is its title up to the first "-" ("07b-software-parser" -> "07b"),
// the kit's rule (core/entry_types/naming.py `_is_called`); a title without "-" has no code for the UI.
export function stageCodeOf(title: string): string | undefined {
  const i = title.indexOf("-");
  return i > 0 ? title.slice(0, i) : undefined;
}
