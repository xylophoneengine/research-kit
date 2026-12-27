import { expect, test } from "vitest";
import { diffLineClass, diffParts } from "@/components/pane/DiffView";

// CX3 (T-143, D-159): the Diff tab colours patch lines by class; the file header
// lines (`diff --git`, `index`, `---`, `+++`) are meta, not add or del
test("diffLineClass: add, del, hunk, meta, context (CX3)", () => {
  const cls = (line: string): string => diffLineClass(line);
  expect(cls("+added line")).toBe("add");
  expect(cls("+")).toBe("add");
  expect(cls("-removed line")).toBe("del");
  expect(cls("-")).toBe("del");
  expect(cls("@@ -1,2 +1,3 @@ def f():")).toBe("hunk");
  expect(cls("diff --git a/x.py b/x.py")).toBe("meta");
  expect(cls("index 1234567..89abcde 100644")).toBe("meta");
  expect(cls("--- a/x.py")).toBe("meta");
  expect(cls("+++ b/x.py")).toBe("meta");
  expect(cls("--- /dev/null")).toBe("meta");
  expect(cls("+++ /dev/null")).toBe("meta");
  expect(cls(" unchanged line")).toBe("context");
  expect(cls("")).toBe("context");
  // past the first "@@" the first character alone decides: an SQL remark that was removed
  const d = diffParts("h", "--- a/q.sql\n+++ b/q.sql\n@@ -1 +1 @@\n--- old\n+++ x");
  expect(d.lines.map((l, i) => diffLineClass(l, i >= d.head))).toEqual(["hunk", "del", "add"]);
});

// ---- viewer round T-288 ------------------------------------------------------------
