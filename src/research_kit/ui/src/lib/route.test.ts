import { expect, test } from "vitest";
import { formatRoute, parseRoute, projectName, TABS } from "@/lib/route";

test("route round trip", () => {
  const h = "#/board?status=done&type=task,debt&stage=S-1,-&owner=user&q=a%20b&e=D-1";
  expect(formatRoute(parseRoute(h))).toBe(h);
  expect(parseRoute("")).toMatchObject({ tab: "overview", status: null, e: null, q: "" });
  expect(parseRoute("#/DF-14")).toMatchObject({ tab: "list", e: "DF-14" });
  expect(parseRoute("#/nope?status=all")).toMatchObject({ tab: "list", status: [] });
});

test("projectName: last path segment, any separator", () => {
  expect(projectName("/srv/work/research-kit-ui")).toBe("research-kit-ui");
  expect(projectName("/a/b/proj/")).toBe("proj");
  expect(projectName("C:\\work\\proj\\")).toBe("proj");
  expect(projectName("/")).toBe("/");
  expect(projectName("")).toBe("");
});

test("parseRoute: an address that names an entry opens it", () => {
  expect([parseRoute("#/e/D-769").tab, parseRoute("#/e/D-769").e]).toEqual(["list", "D-769"]);
});

test("exact does not outlive id mode: id off drops exact=1 from the route (T-34)", () => {
  const on = parseRoute("#/list?q=T-1&idonly=1&exact=1");
  expect(formatRoute({ ...on, idOnly: false })).toBe("#/list?q=T-1");
  expect(formatRoute(parseRoute("#/list?q=T-1&exact=1"))).toBe("#/list?q=T-1");
  expect(parseRoute(formatRoute({ ...on, idOnly: false })).exact).toBe(false);
});

test("B8: the tab list is one list; every tab parses back to itself", () => {
  expect(TABS).toEqual(["overview", "list", "board", "stages", "timeline", "notes", "inbox"]);
  for (const t of TABS) expect(parseRoute(`#/${t}`).tab).toBe(t);
  expect(parseRoute("#/nope").tab).toBe("list");
});
