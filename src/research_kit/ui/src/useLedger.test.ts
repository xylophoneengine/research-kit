import { expect, test, vi } from "vitest";
import { fetchHead, type Head } from "@/lib/api";
import { makeProbe } from "@/useLedger";

test("DB-191: a head function that throws at once is a failed probe, the poll is not stuck busy", async () => {
  const head = vi.fn((): Promise<Head> => {
    throw new TypeError("AbortSignal.timeout is not a function");
  });
  const got: (Head | null)[] = [];
  const probe = makeProbe(head, (x) => got.push(x), () => true);
  await probe(true);
  expect(got).toEqual([null]);
  await probe(true);
  expect(head).toHaveBeenCalledTimes(2); // busy was cleared
  expect(got).toEqual([null, null]);
});

test("DB-188 F4: a probe that never answers times out; the poll is free again and probes on", async () => {
  // a server that never answers: the fetch settles only through its abort signal
  vi.stubGlobal("fetch", (_u: string, init: RequestInit) =>
    new Promise((_ok, fail) => init.signal?.addEventListener("abort", () => fail(new Error("timed out")))));
  try {
    const head = vi.fn(() => fetchHead(20));
    const got: (Head | null)[] = [];
    const probe = makeProbe(head, (x) => got.push(x), () => true);
    const first = probe(true);
    await probe(); // one probe at a time: skipped while the first is open
    expect(head).toHaveBeenCalledTimes(1);
    await first;
    expect(got).toEqual([null]); // the timeout counts as a failed probe
    void probe();
    expect(head).toHaveBeenCalledTimes(2); // not stuck busy
    // a hidden page is not probed, except the first probe (the first load)
    const hidden = vi.fn(() => Promise.resolve({ ledger: "a", notes: "x" }));
    const p2 = makeProbe(hidden, () => {}, () => false);
    await p2();
    expect(hidden).not.toHaveBeenCalled();
    await p2(true);
    expect(hidden).toHaveBeenCalledTimes(1);
  } finally {
    vi.unstubAllGlobals();
  }
});
