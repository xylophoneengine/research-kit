// @vitest-environment jsdom
// The live loop (B1, DB-187): useLive with the real useLedger / useNotes, a fake fetch
// (lib/fakeServer.ts) and fake timers. Each test is a statement of the loop's contract:
// what is fetched when, and what the page shows when the server goes away.
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { entry, newServer, stubFetch, type FakeServer } from "@/lib/fakeServer";
import { POLL_MS, useLedger, useLive, useNotes } from "@/useLedger";

function Page() {
  const l = useLedger();
  const n = useNotes();
  useLive(l.reload, n.reload);
  return (
    <div>
      <p data-testid="repo">{l.ledger?.repo ?? "-"}</p>
      <p data-testid="ledger-error">{l.error ?? "ok"}</p>
      <p data-testid="notes-error">{n.error ?? "ok"}</p>
    </div>
  );
}

let server: FakeServer;
const hidden = (v: boolean): void => {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (v ? "hidden" : "visible") });
};
// let the promises of the fetches in flight settle
const settle = (): Promise<void> => act(async () => {});
const advance = (ms: number): Promise<void> =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
const calls = (): [number, number, number] => [
  server.calls["/api/head"], server.calls["/api/entries"], server.calls["/api/notes"],
];

beforeEach(() => {
  vi.useFakeTimers();
  hidden(false);
  server = newServer([entry("T-1")]);
  stubFetch(server);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete (document as { visibilityState?: unknown }).visibilityState;
});

describe("first load", () => {
  test("loads the ledger and the notes once, at once", async () => {
    const v = render(<Page />);
    await settle();
    expect(calls()).toEqual([1, 1, 1]);
    expect(v.getByTestId("repo").textContent).toBe("/r");
  });

  test("also when the page is hidden at load (a tab opened in the background)", async () => {
    hidden(true);
    const v = render(<Page />);
    await settle();
    expect(calls()).toEqual([1, 1, 1]);
    expect(v.getByTestId("repo").textContent).toBe("/r");
  });
});

describe("the poll", () => {
  test("one probe every POLL_MS while the page is visible", async () => {
    render(<Page />);
    await settle();
    await advance(POLL_MS);
    expect(calls()[0]).toBe(2);
    await advance(POLL_MS);
    expect(calls()[0]).toBe(3);
    await advance(POLL_MS - 1);
    expect(calls()[0]).toBe(3);
  });

  test("no probe while the page is hidden; the page showing again probes at once", async () => {
    render(<Page />);
    await settle();
    hidden(true);
    await advance(POLL_MS * 5);
    expect(calls()[0]).toBe(1);
    hidden(false);
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(calls()[0]).toBe(2);
  });

  test("the window gaining focus probes at once, also between two ticks", async () => {
    render(<Page />);
    await settle();
    await advance(POLL_MS / 2);
    expect(calls()[0]).toBe(1);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(calls()[0]).toBe(2);
  });

  test("one probe at a time: a probe still waiting for its answer is not joined by a tick or a focus (DB-195)", async () => {
    render(<Page />);
    await settle();
    let release: () => void = () => {};
    server.gate = new Promise<void>((r) => {
      release = r;
    });
    await advance(POLL_MS); // the second probe starts and waits
    expect(calls()[0]).toBe(2);
    await advance(POLL_MS * 3);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    expect(calls()[0]).toBe(2); // no third probe while the second waits
    server.gate = null;
    release();
    await settle();
    await advance(POLL_MS);
    expect(calls()[0]).toBe(3); // free again once it ended
  });

  test("unchanged stamps fetch nothing again", async () => {
    render(<Page />);
    await settle();
    await advance(POLL_MS * 3);
    expect(calls()).toEqual([4, 1, 1]);
  });

  test("a changed ledger stamp reloads the ledger only", async () => {
    const v = render(<Page />);
    await settle();
    server.head = { ledger: "2", notes: "1" };
    server.ledger = { ...server.ledger, repo: "/r2" };
    await advance(POLL_MS);
    expect(calls()).toEqual([2, 2, 1]);
    expect(v.getByTestId("repo").textContent).toBe("/r2");
  });

  test("a changed notes stamp reloads the notes only", async () => {
    render(<Page />);
    await settle();
    server.head = { ledger: "1", notes: "2" };
    await advance(POLL_MS);
    expect(calls()).toEqual([2, 1, 2]);
  });

  test("a failed reload is fetched again on the third probe after it, though the stamp did not change (DB-188 F3, DB-192 L2)", async () => {
    const v = render(<Page />);
    await settle();
    server.head = { ledger: "2", notes: "1" };
    server.failLedger = 1;
    await advance(POLL_MS);
    expect(calls()).toEqual([2, 2, 1]);
    expect(v.getByTestId("ledger-error").textContent).toBe("ledger read failed");
    expect(v.getByTestId("repo").textContent).toBe("/r"); // the last good data stays
    await advance(POLL_MS * 2); // same stamps as the probe before: not refetched on every probe
    expect(calls()).toEqual([4, 2, 1]);
    expect(v.getByTestId("ledger-error").textContent).toBe("ledger read failed");
    await advance(POLL_MS); // the third probe after the failure fetches it again
    expect(calls()).toEqual([5, 3, 1]);
    expect(v.getByTestId("ledger-error").textContent).toBe("ok");
    await advance(POLL_MS); // and now nothing is left to fetch
    expect(calls()).toEqual([6, 3, 1]);
  });
});

describe("unmount (DB-195)", () => {
  test("the tick, the focus and the visibility listener are gone: nothing is probed any more", async () => {
    const v = render(<Page />);
    await settle();
    v.unmount();
    await advance(POLL_MS * 3);
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(calls()).toEqual([1, 1, 1]);
  });

  test("a probe that answers after the unmount loads nothing", async () => {
    const v = render(<Page />);
    await settle();
    let release: () => void = () => {};
    server.gate = new Promise<void>((r) => {
      release = r;
    });
    server.head = { ledger: "2", notes: "2" }; // what the late answer would load
    await advance(POLL_MS); // the second probe is waiting
    v.unmount();
    server.gate = null;
    release();
    await settle();
    expect(calls()).toEqual([2, 1, 1]);
  });
});

describe("server down", () => {
  test("shows the error on both parts, once; recovery clears it and loads both again", async () => {
    const v = render(<Page />);
    await settle();
    server.down = true;
    await advance(POLL_MS);
    // the failed probe loads both once: their errors show
    expect(calls()).toEqual([2, 2, 2]);
    expect(v.getByTestId("ledger-error").textContent).toBe("fetch failed");
    expect(v.getByTestId("notes-error").textContent).toBe("fetch failed");
    expect(v.getByTestId("repo").textContent).toBe("/r"); // last good data stays
    await advance(POLL_MS * 3); // still down: the probes go on, the loads do not
    expect(calls()).toEqual([5, 2, 2]);
    server.down = false;
    await advance(POLL_MS);
    expect(calls()).toEqual([6, 3, 3]);
    expect(v.getByTestId("ledger-error").textContent).toBe("ok");
    expect(v.getByTestId("notes-error").textContent).toBe("ok");
  });

  test("down at the first load: the error shows, the next answer loads", async () => {
    server.down = true;
    const v = render(<Page />);
    await settle();
    expect(v.getByTestId("ledger-error").textContent).toBe("fetch failed");
    expect(v.getByTestId("repo").textContent).toBe("-");
    server.down = false;
    await advance(POLL_MS);
    expect(v.getByTestId("ledger-error").textContent).toBe("ok");
    expect(v.getByTestId("repo").textContent).toBe("/r");
  });
});
