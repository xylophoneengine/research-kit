import { expect, test } from "vitest";
import { logTime } from "@/components/timeline/Log";
import { fmtTs } from "@/lib/entry";
import { d1, ev, t1 } from "@/lib/testEntries";

test("B6: a log line has the detail pane's time; an add that stands on the entry's own date has none", () => {
  const ts = "2026-11-14T09:00:00+01:00";
  expect(logTime(ev(1, ts, "set", "D-1", {}), d1)).toBe(fmtTs(ts).slice(11));
  expect(logTime(ev(1, ts, "add", "T-1", {}), t1)).toBe(fmtTs(ts).slice(11));
  expect(logTime(ev(1, ts, "add", "D-1", {}), d1)).toBe("");
});
