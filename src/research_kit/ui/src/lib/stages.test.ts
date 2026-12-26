import { expect, test } from "vitest";
import { stageCodes } from "@/lib/links";
import { cardStage, orderStages, stageCodeOf, stageNumber, underStages } from "@/lib/stages";
import type { Entry } from "@/lib/types";
import { ids, s1, st, t2, vst } from "@/lib/testEntries";

test("stageCodeOf / stageCodes follow the kit rule: title up to the first dash", () => {
  expect(stageCodeOf("paper-plan")).toBe("paper");
  expect(stageCodeOf("03b-software-parser")).toBe("03b");
  expect(stageCodeOf("stage one")).toBeUndefined();
  expect(stageCodeOf("-x")).toBeUndefined();
  expect(Object.fromEntries(stageCodes([st("S-1", "alpha-run"), st("S-2", "no dash")]))).toEqual({ alpha: "S-1" });
});

test("stageNumber / orderStages: opened and planned stages in one order by number (T-56)", () => {
  const st = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });
  const s = [
    st("S-1", "done", "01-software-a"), st("S-2", "open", "02-paper-b"),
    st("S-3", "planned", "paper-c"), st("S-4", "planned", "paper-d"),
    st("S-5", "planned", "paper-e"), st("S-6", "shelved", "paper-f"),
    st("S-7", "dropped", "old-name"), st("S-8", "planned", "paper-g"),
    st("S-9", "done", "02b-paper-h"),
  ];
  // the kit's forecast: S-5 is a follow-up of 01, S-8 is planned but missing from it
  const fc = { "S-3": "~03", "S-4": "~04", "S-5": "~01b" };
  expect(s.map((e) => stageNumber(e, fc))).toEqual(["01", "02", "~03", "~04", "~01b", "", "", "", "02b"]);
  const ids = (es: Entry[]): string[] => es.map((e) => e.id);
  // number first, then letter (none before b); no number last, by id number
  expect(ids(orderStages(s, fc, 1))).toEqual(["S-1", "S-5", "S-2", "S-9", "S-3", "S-4", "S-6", "S-7", "S-8"]);
  // descending: the numbers reversed, numberless still last, in the same direction
  expect(ids(orderStages(s, fc, -1))).toEqual(["S-4", "S-3", "S-9", "S-2", "S-5", "S-1", "S-8", "S-7", "S-6"]);
  // an older kit sends no plan: planned stages have no number, they go last
  expect(ids(orderStages(s, undefined, 1))).toEqual(["S-1", "S-2", "S-9", "S-3", "S-4", "S-5", "S-6", "S-7", "S-8"]);
  expect(s.map((e) => e.id)).toEqual(["S-1", "S-2", "S-3", "S-4", "S-5", "S-6", "S-7", "S-8", "S-9"]); // input untouched
});

// T-133 (D-143): the chip is the stage id with the stage title as tooltip; a planned
// stage's chip is dashed (planned); a planned or shelved stage dims its cards
test("cardStage: chip, tooltip, planned, dimming (T-133)", () => {
  const stg = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });
  const all = [
    stg("S-1", "open", "01-software-a"), stg("S-2", "done", "02-paper-b"),
    stg("S-3", "planned", "paper-c"), stg("S-4", "shelved", "paper-d"),
  ];
  const by = new Map(all.map((e) => [e.id, e]));
  const of = (stage: string): ReturnType<typeof cardStage> => cardStage({ ...t2, stage }, by);
  const tag = (i: number, planned: boolean, dim: boolean): ReturnType<typeof cardStage> =>
    ({ chip: all[i].id, stageTitle: all[i].title, planned, dim });
  expect(of("S-1")).toEqual(tag(0, false, false));
  expect(of("S-2")).toEqual(tag(1, false, false));
  expect(of("S-3")).toEqual(tag(2, true, true));
  expect(of("S-4")).toEqual(tag(3, false, true)); // shelved: dimmed, not dashed
  expect(of("")).toEqual({ chip: "", stageTitle: "", planned: false, dim: false }); // backlog
  expect(of("S-9")).toEqual({ chip: "", stageTitle: "", planned: false, dim: false }); // a stage the ledger lacks
  expect(cardStage(all[2], by)).toEqual(tag(2, true, true)); // a stage card is its own
});

// R15d (I4): a number only for a title in the kit's stage form
test("stageNumber: a title that is no stage title shows no number (T-96, R15)", () => {
  const e = (title: string, status = "open"): Entry => vst("S-1", status, title);
  expect(stageNumber(e("2026-retro"), undefined)).toBe("");
  expect(stageNumber(e("03-paper"), undefined)).toBe(""); // no topic part
  expect(stageNumber(e("old-name", "dropped"), undefined)).toBe("");
  expect(stageNumber(e("01-software-a"), undefined)).toBe("01"); // the form stays
  expect(stageNumber(e("03b-paper-x", "done"), undefined)).toBe("03b");
  expect(stageNumber(e("paper-c", "planned"), { "S-1": "~03" })).toBe("~03"); // planned: the forecast
});

test("underStages: stage cards in no. order, each followed by its entries in the incoming order (T-64, T-96)", () => {
  const st = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });
  const e = (id: string, stage: string): Entry => ({ ...t2, id, stage, shown: "planned" });
  const a = st("S-2", "planned", "paper-b"), b = st("S-3", "planned", "paper-c");
  const fc = { "S-2": "~03", "S-3": "~02" };
  const col = [e("T-9", "S-2"), a, e("T-4", "S-3"), b, e("T-3", "S-2"), e("T-7", "S-9")];
  // (T-96) inside a group the incoming order stays (T-9 before T-3), not by id; T-7: no stage card here, last
  expect(ids(underStages(col, fc))).toEqual(["S-3", "T-4", "S-2", "T-9", "T-3", "T-7"]);
  expect(ids(underStages([e("T-1", "S-2")], undefined))).toEqual(["T-1"]);
  expect(ids(underStages([], fc))).toEqual([]);
});

// T-105 R4 (DB-73): `stageNumber` follows the core's rule (core/entry_types/naming.py `_is_called`): an
// imported stage (the payload marks it `extra.imported: true`) or one whose title has
// the stage form shows its code, the title up to the first "-"; any other stage has none
test("stageNumber: an imported stage shows its code, a title of no stage form does not (T-105, R4)", () => {
  const imp = (title: string): Entry => ({ ...vst("S-1", "done", title), extra: { imported: true } });
  expect(stageNumber(imp("2026-retro"), undefined)).toBe("2026");
  expect(stageNumber(imp("phase-one"), undefined)).toBe("phase");
  expect(stageNumber(imp("03b-paper-scan"), undefined)).toBe("03b");
  expect(stageNumber(vst("S-1", "done", "2026-retro"), undefined)).toBe(""); // kit-made, no stage form
  expect(stageNumber(vst("S-1", "open", "03b-paper-scan"), undefined)).toBe("03b");
  // the code of an imported stage that has a number sorts as one
  const s = [imp("2026-retro"), { ...vst("S-3", "done", "01-software-a") }, vst("S-4", "dropped", "old-name")]
    .map((e, i) => ({ ...e, id: `S-${i + 2}` }));
  expect(orderStages(s, undefined, 1).map((e) => e.id)).toEqual(["S-3", "S-2", "S-4"]);
});
