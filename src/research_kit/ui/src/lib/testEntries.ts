// entries, addresses and lines that the tests of the library share
import { labelIndex, stageCodes } from "@/lib/links";
import { parseRoute } from "@/lib/route";
import type { Entry, Ev, Ledger } from "@/lib/types";

export const base = {
  links: [], extra: {},
  created: "2026-11-13T09:00:00+01:00", updated: "2026-11-13T09:00:00+01:00",
};

export const t1: Entry = { ...base, id: "T-1", type: "task", title: "first", status: "running",
  owner: "x", stage: "", started: "2026-11-13T12:05:00+01:00" };

export const t2: Entry = { ...base, id: "T-2", type: "task", title: "second", status: "open",
  owner: "", stage: "S-1" };

export const d1: Entry = { ...base, id: "D-1", type: "decision", title: "pick one",
  status: "done", owner: "user", stage: "", links: ["T-1", "X-9"],
  extra: { legacy_id: "D-07", date: "2026-10-01" } };

export const s1: Entry = { ...base, id: "S-1", type: "stage", title: "stage one",
  status: "open", owner: "lead", stage: "" };

export const L: Ledger = {
  repo: "/r", entries: [t1, t2, d1, s1],
  types: { task: "T", stage: "S", decision: "D" },
};

export const route = parseRoute;

export const ids = (es: Entry[]): string[] => es.map((e) => e.id);

export const st = (id: string, title: string): Entry => ({ ...base, id, type: "stage", title, status: "open", owner: "", stage: "" });

export const stages = [st("S-7", "03b-software-parser"), st("S-8", "07-paper-plan"), st("S-3", "05-a"), st("S-4", "05-b"), s1];

export const codes = stageCodes(stages);

export const sids = new Set(["S-7", "S-8", "T-1"]);

// labels: kit 0.2.0 names an entry by extra.legacy_id; "<stage code>/<work item>"
export const lab = (id: string, legacy: string, stage = ""): Entry =>
  ({ ...base, id, type: "task", title: `t ${id}`, status: "open", owner: "", stage, extra: { legacy_id: legacy } });

export const w1 = lab("T-11", "03b/W1", "S-7");

export const w2 = lab("T-12", "03b/W2", "S-7");

export const x2 = lab("T-13", "09/W2");

export const lbs = labelIndex([w1, w2, x2, lab("T-14", "dup"), lab("T-15", "dup"), t1]);

export const sids2 = new Set(["S-7", "S-8", "T-1", "T-11", "T-12", "T-13"]);

// a line of the ledger; `_n`: its place, for the reader
export const ev = (_n: number, ts: string, e: "add" | "set", id: string, f: Record<string, unknown>): Ev =>
  ({ ts, who: "lead", ev: e, id, f });

export const vst = (id: string, status: string, title: string): Entry => ({ ...s1, id, status, title });

// the local calendar day of a timestamp, computed here without fmtTs
export const localDay = (ts: string): string => {
  const d = new Date(ts);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
