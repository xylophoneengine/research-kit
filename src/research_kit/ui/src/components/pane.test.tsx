// @vitest-environment jsdom
// DOM tests (DB-187) of what the static-render tests cannot see: a typed note draft that
// has to survive a live reload (DB-121), and a column sort click in the notes table (DB-125).
import { act, cleanup, fireEvent, render, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import App from "@/App";
import { NotesTab } from "@/components/Notes";
import { entry, newServer, stubFetch } from "@/lib/fakeServer";
import { neighbour, type Note } from "@/lib/ledger";
import { POLL_MS } from "@/useLedger";

beforeEach(() => {
  vi.useFakeTimers();
  Element.prototype.scrollIntoView = (): void => {};
  location.hash = "";
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("a typed note draft survives a live reload in which the entry gets its first file trace (DB-121)", async () => {
  const server = newServer([entry("T-1")]);
  stubFetch(server);
  location.hash = "#/T-1";
  const v = render(<App />);
  await act(async () => {});
  const draft = v.getByLabelText("new note on T-1") as HTMLTextAreaElement;
  fireEvent.change(draft, { target: { value: "half a thought" } });
  expect(draft.value).toBe("half a thought");
  expect(v.queryByRole("tab", { name: "Diff" })).toBeNull(); // no trace yet: no tab list

  // the entry gets a branch and a commit; the stamp of the ledger moves
  server.ledger = {
    ...server.ledger,
    entries: [entry("T-1", { branch: "t/T-1", commits: ["abc1234"], files: [{ path: "a.py", old: "", status: "A", add: 1, del: 0, commit: "abc1234" }] })],
  };
  server.head = { ledger: "2", notes: "1" };
  await act(async () => {
    await vi.advanceTimersByTimeAsync(POLL_MS);
  });

  expect(server.calls["/api/ledger"]).toBe(2); // the reload did happen
  expect(v.getByRole("tab", { name: "Diff" })).toBeTruthy(); // and the pane shows the trace
  const after = v.getByLabelText("new note on T-1") as HTMLTextAreaElement;
  expect(after).toBe(draft); // the same element: the pane did not remount
  expect(after.value).toBe("half a thought");
});

const note = (id: string, author: string, text: string, created: string): Note => ({
  id, text, links: [], author, created, updated: created, history: [],
});
const ROWS = [
  note("N-3", "mia", "c", "2026-11-27T12:00:00+01:00"),
  note("N-1", "zed", "a", "2026-11-27T10:00:00+01:00"),
  note("N-2", "abe", "b", "2026-11-27T11:00:00+01:00"),
];
const noop = (): void => {};

test("a notes column header click sorts: ascending, descending, then the incoming order (DB-125)", () => {
  const v = render(<NotesTab rows={ROWS} total={3} error={null} selected={null} onSelect={noop} onStep={noop} />);
  const ids = (): string[] =>
    [...v.container.querySelectorAll("tr[data-row]")].map((r) => r.getAttribute("data-row") ?? "");
  const th = (name: string): HTMLElement => v.getByRole("columnheader", { name: new RegExp(name) });
  const click = (name: string): void => {
    fireEvent.click(within(th(name)).getByRole("button"));
  };

  expect(ids()).toEqual(["N-3", "N-1", "N-2"]);
  expect(th("author").getAttribute("aria-sort")).toBe("none");

  click("author");
  expect(th("author").getAttribute("aria-sort")).toBe("ascending");
  expect(ids()).toEqual(["N-2", "N-3", "N-1"]); // abe, mia, zed

  click("author");
  expect(th("author").getAttribute("aria-sort")).toBe("descending");
  expect(ids()).toEqual(["N-1", "N-3", "N-2"]); // zed, mia, abe

  click("author");
  expect(th("author").getAttribute("aria-sort")).toBe("none");
  expect(ids()).toEqual(["N-3", "N-1", "N-2"]);

  click("id"); // another column: numbers by value, N-1 before N-3
  expect(th("id").getAttribute("aria-sort")).toBe("ascending");
  expect(th("author").getAttribute("aria-sort")).toBe("none");
  expect(ids()).toEqual(["N-1", "N-2", "N-3"]);
});

test("a hand-sorted notes table hands App the shown order, so the pane steps by it after a remove (DB-190)", () => {
  const shown = { current: [] as string[] };
  const v = render(<NotesTab rows={ROWS} total={3} error={null} shown={shown} selected={null} onSelect={noop} onStep={noop} />);
  expect(shown.current).toEqual(["N-3", "N-1", "N-2"]);
  fireEvent.click(within(v.getByRole("columnheader", { name: /author/ })).getByRole("button"));
  expect(shown.current).toEqual(["N-2", "N-3", "N-1"]); // abe, mia, zed
  // App removes N-2: the pane moves to the next shown row, N-3 (the default order would give N-1)
  expect(neighbour(shown.current.map((id) => ({ id })), "N-2")).toBe("N-3");
});
