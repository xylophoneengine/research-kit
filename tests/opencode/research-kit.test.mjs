// node --test suite of the opencode plugin research-kit.js (0.3.4 W7, run by
// test-opencode-plugin.sh). The plugin is loaded with a fake opencode ctx and a fake
// launcher: a temp folder holds opencode/research-kit.mjs (a copy of the plugin; Node
// reads a .js ES module beside no package.json as CommonJS) and hooks/rk-hook.sh, which
// records each call (event, RK_HARNESS, RK_PLUGIN_ROOT, $PWD, the stdin as raw text) in
// $FAKE_DIR/calls.tsv, prints $FAKE_DIR/<event>.out and exits $FAKE_DIR/<event>.rc.
// The records of the replay fixture (test_opencode_fixtures-2.5.1.jsonl, the one
// contract with test_opencode_hook.py) are fired as recorded; each stdin is compared as
// serialized text (D2). The guard rules are not here: they live in rk's hook module.
import { test, after } from "node:test";
import assert from "node:assert/strict";
import {
  copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync,
  rmSync, writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { delimiter, dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const PLUGIN = join(HERE, "..", "..", "adapters", "plugin", "opencode", "research-kit.js");
const FIXTURE = join(HERE, "..", "test_opencode_fixtures-2.5.1.jsonl");
// the placeholder rule of test_opencode_hook.py: {ses3} -> ses_ and 26 digits
const id = (_, kind, n) => `${kind}_${String(Number(n)).padStart(26, "0")}`;
const RECORDS = readFileSync(FIXTURE, "utf8")
  .replace(/\{(ses|msg|call)([0-9]+)\}/g, id)
  .split("\n").filter(Boolean).map((line) => JSON.parse(line));
const R = Object.fromEntries(RECORDS.map((r) => [r.name, r]));

const FAKE = `#!/bin/bash
in="$(cat)"
printf '%s\\t%s\\t%s\\t%s\\t%s\\n' "$1" "\${RK_HARNESS-}" "\${RK_PLUGIN_ROOT-}" \\
  "$(cygpath -w -l "$PWD" 2>/dev/null || echo "$PWD")" "$in" >>"$FAKE_DIR/calls.tsv"
while [ -f "$FAKE_DIR/$1.hold" ]; do sleep 0.02; done
[ ! -f "$FAKE_DIR/$1.out" ] || cat "$FAKE_DIR/$1.out"
[ ! -f "$FAKE_DIR/$1.rc" ] || exit "$(cat "$FAKE_DIR/$1.rc")"
exit 0
`;
// native: Windows' long name, as cygpath -l above gives it (its temp folder may be RUNNER~1)
const BASE = realpathSync.native(mkdtempSync(join(tmpdir(), "rk-oc-plugin-")));
after(() => rmSync(BASE, { recursive: true, force: true }));
mkdirSync(join(BASE, "opencode"));
mkdirSync(join(BASE, "hooks"));
copyFileSync(PLUGIN, join(BASE, "opencode", "research-kit.mjs"));
writeFileSync(join(BASE, "hooks", "rk-hook.sh"), FAKE);
const COPY = pathToFileURL(join(BASE, "opencode", "research-kit.mjs")).href;
const plugin = (await import(COPY)).default;

const logs = [];
console.error = (...a) => { logs.push(a.join(" ")); };

let n = 0;
function folder(name) {
  const d = join(BASE, `${name}-${++n}`);
  mkdirSync(d);
  return d;
}

function fill(v, dir) { // {cwd} -> dir in every string, a new object, key order kept
  if (typeof v === "string") return v.replaceAll("{cwd}", dir);
  if (Array.isArray(v)) return v.map((x) => fill(x, dir));
  if (v && typeof v === "object") {
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, fill(x, dir)]));
  }
  return v;
}

const input = (name, dir) => fill(R[name].hook.input, dir);
const sessionsOf = (r) => (r.session ? { [r.hook.input.sessionID]: r.session } : {});
const json = (o) => JSON.stringify(o);
const decide = (d, reason) => json({ hookSpecificOutput: {
  hookEventName: "PreToolUse", permissionDecision: d, permissionDecisionReason: reason,
} });
const ASK = (reason) => decide("ask", reason);
const DENY = (reason) => decide("deny", reason);
const LEAD = R["shell-echo"].hook.input.sessionID;
const CHILD = R["child-shell"].hook.input.sessionID;
const NOTES = "research-kit-notes"; // the instructions entry of a turn's texts
const pause = (ms) => new Promise((r) => setTimeout(r, ms));
const COMPACTED = "event.session.compaction.ended";

function fakeCtx(dir, sessions) {
  const hooks = new Map();
  const puts = []; // the start block's, as called
  // the entries as opencode 2.6.6 keeps them: the same value again, or a removal of
  // none, changes nothing; a change is told to the model and shown to the user
  const entries = new Map();
  const told = []; // [value or null] of each change of the notes entry
  const change = (a, value) => {
    const k = `${a.sessionID}/${a.key}`;
    if ((entries.get(k) ?? null) === value) return;
    if (value === null) entries.delete(k);
    else entries.set(k, value);
    if (a.key === NOTES) told.push(value);
  };
  const entry = {
    put: async (a) => {
      if (a.key !== NOTES) puts.push(a);
      change(a, a.value);
    },
    remove: async (a) => change(a, null),
  };
  const queue = [];
  let wake = null;
  let handled = null;
  const domain = (d) => ({
    hook: async (name, cb) => {
      const k = `${d}.${name}`;
      hooks.set(k, [...(hooks.get(k) ?? []), cb]);
    },
  });
  const ctx = {
    location: { directory: dir, project: { id: "p1", directory: dir } },
    tool: domain("tool"),
    permission: domain("permission"),
    session: {
      ...domain("session"),
      get: async ({ sessionID: s }) => ({ id: s, agent: "build", ...sessions[s] }),
      instructions: { entry },
    },
    event: {
      // an async queue; the plugin asking for the next event = the last one is handled
      subscribe: ({ signal }) => ({
        [Symbol.asyncIterator]() { return this; },
        async next() {
          if (handled) { handled(); handled = null; }
          for (;;) {
            if (signal?.aborted) return { done: true, value: undefined };
            if (queue.length) {
              const [ev, done] = queue.shift();
              handled = done;
              return { done: false, value: ev };
            }
            await new Promise((r) => {
              wake = r;
              signal?.addEventListener("abort", r, { once: true });
            });
          }
        },
        async return() { return { done: true, value: undefined }; },
      }),
    },
  };
  const emit = (ev) => new Promise((done) => { queue.push([ev, done]); wake?.(); });
  return {
    ctx, hooks, puts, entries, told, entry,
    async fire(kind, e) { // hook.kind of the fixture: <domain>.<name>
      if (kind.startsWith("event.")) await emit(e);
      else for (const cb of hooks.get(kind) ?? []) await cb(e);
      return e;
    },
  };
}

async function start(sessions = {}, dir = folder("repo")) {
  const fake = folder("fake");
  process.env.FAKE_DIR = fake;
  const f = fakeCtx(dir, sessions);
  f.dir = dir;
  f.dispose = await plugin.setup(f.ctx);
  f.answer = (event, out, rc = 0) => { // this load's fake answers the next calls
    process.env.FAKE_DIR = fake;
    writeFileSync(join(fake, `${event}.out`), out);
    writeFileSync(join(fake, `${event}.rc`), String(rc));
  };
  f.calls = () => {
    const p = join(fake, "calls.tsv");
    if (!existsSync(p)) return [];
    return readFileSync(p, "utf8").split("\n").filter(Boolean).map((line) => {
      const [event, harness, root, pwd, ...rest] = line.split("\t");
      return { event, harness, root, pwd, stdin: rest.join("\t") };
    });
  };
  // hold(event): its next call waits, once made, for the function this returns
  f.hold = (event) => {
    writeFileSync(join(fake, `${event}.hold`), "");
    return () => rmSync(join(fake, `${event}.hold`));
  };
  f.called = async (event, times) => { // until the event was called that often
    const end = Date.now() + 60000; // or node never ends, and the gate shows nothing
    while (f.calls().filter((c) => c.event === event).length < times) {
      assert.ok(Date.now() < end, `${event} was not called ${times} times`);
      await pause(5);
    }
  };
  // the turn's texts as the session's next request has them, "" for no entry
  f.notes = (sid = LEAD) => f.entries.get(`${sid}/${NOTES}`) ?? "";
  f.before = (name = "shell-echo") => f.fire("tool.execute.before", input(name, dir));
  f.prompt = (name = "prompt") => f.fire("session.prompt", input(name, dir));
  f.evaluate = (over = {}) =>
    f.fire("permission.evaluate", { ...input("permission-shell-echo", dir), ...over });
  return f;
}

test("stdin per recorded hook object equals the fixture", async () => {
  for (const r of RECORDS) {
    const f = await start(sessionsOf(r));
    await f.fire(r.hook.kind, input(r.name, f.dir));
    const calls = f.calls();
    if (r.event === null) {
      assert.deepEqual(calls, [], r.name);
    } else {
      const mine = calls.filter((c) => c.event === r.event);
      assert.equal(mine.length, 1, r.name);
      assert.equal(mine[0].stdin, json(fill(r.stdin, f.dir)), r.name);
      assert.equal(mine[0].harness, "opencode", r.name);
      assert.equal(mine[0].root, BASE, r.name);
    }
    await f.dispose();
  }
});

test("the launcher runs in the instance directory (D1)", async () => {
  const f = await start();
  await f.before();
  assert.notEqual(f.dir, process.cwd());
  assert.deepEqual(f.calls().map((c) => [c.event, c.pwd]), [["pre-tool", f.dir]]);
  await f.dispose();
});

test("deny throws with the reason", async () => {
  const f = await start();
  f.answer("pre-tool", DENY("Deleting is off."));
  await assert.rejects(f.before(), { message: "Deleting is off." });
  assert.equal((await f.evaluate()).effect, "allow");
  f.answer("pre-tool", DENY("Search once.")); // a question to the user (D-640)
  await assert.rejects(f.before("question"), { message: "Search once." });
  await f.dispose();
});

test("ask becomes an approval prompt in evaluate, once", async () => {
  const f = await start();
  f.answer("pre-tool", ASK("rk asks before this call."));
  await f.before();
  const e1 = await f.evaluate();
  assert.equal(e1.effect, "ask");
  assert.equal(e1.message, "rk asks before this call.");
  const e2 = await f.evaluate();
  assert.equal(e2.effect, "allow");
  assert.equal("message" in e2, false);
  // forgotten after the call ran, and at the session's next prompt
  await f.before();
  const done = { ...input("shell-echo", f.dir), status: "error" };
  await f.fire("tool.execute.after", done);
  assert.equal((await f.evaluate()).effect, "allow");
  await f.before();
  await f.prompt();
  assert.equal((await f.evaluate()).effect, "allow");
  await f.dispose();
});

test("ask never weakens a deny", async () => {
  const f = await start();
  f.answer("pre-tool", ASK("rk asks before this call."));
  await f.before();
  const e = await f.evaluate({ effect: "deny", message: "user rule" });
  assert.equal(e.effect, "deny");
  assert.equal(e.message, "user rule");
  await f.dispose();
});

test("pre-tool context and prompt recall go to the notes entry for the turn", async () => {
  const f = await start();
  // opencode 2.6.6 drops what a context hook adds to the request
  assert.equal(f.hooks.has("session.context"), false);
  f.answer("prompt", "RECALL pointers\n");
  await f.prompt();
  assert.equal(f.notes(), "RECALL pointers");
  f.answer("pre-tool", json({ hookSpecificOutput: {
    hookEventName: "PreToolUse", additionalContext: "PRE-TOOL context" } }));
  await f.before();
  assert.equal(f.notes(), "RECALL pointers\n\nPRE-TOOL context");
  f.answer("prompt", "");
  await f.prompt();
  assert.equal(f.notes(), "");
  await f.dispose();
});

test("the notes entry changes only when the texts do", async () => {
  const f = await start();
  await f.prompt(); // nothing to say, no entry: opencode shows no line
  await f.before();
  assert.deepEqual(f.told, []);
  f.answer("prompt", "RECALL one");
  await f.prompt();
  await f.before(); // a call without a text
  await f.prompt(); // the same lookup again
  assert.deepEqual(f.told, ["RECALL one"]);
  f.answer("prompt", "");
  await f.prompt(); // no old lookup stands beside the new prompt
  await f.prompt();
  assert.deepEqual(f.told, ["RECALL one", null]);
  await f.dispose();
});

test("notes left by an earlier load are gone at the first prompt", async () => {
  const f = await start();
  f.entries.set(`${LEAD}/${NOTES}`, "OLD lookup"); // opencode keeps entries on disk
  await f.prompt();
  assert.equal(f.notes(), "");
  await f.dispose();
});

test("two calls at once: the slower write does not win over the newer text", async () => {
  const f = await start();
  const put = f.entry.put;
  let begun;
  const writing = new Promise((r) => { begun = r; });
  let slow = true;
  f.entry.put = async (a) => {
    if (slow) { // the first write lands after the next call's rk has answered
      slow = false;
      begun();
      await f.called("pre-tool", 1);
      await pause(200);
    }
    await put(a);
  };
  f.answer("prompt", "RECALL one");
  const first = f.prompt();
  await writing;
  f.answer("pre-tool", json({ systemMessage: "rk failed." }));
  await Promise.all([first, f.before()]);
  assert.equal(f.notes(), "RECALL one\n\nTell the user: rk failed.");
  await f.dispose();
});

test("a failed write of the notes never changes a verdict", async () => {
  const f = await start();
  f.entry.put = async () => { throw new Error("no entry"); };
  const mark = logs.length;
  f.answer("pre-tool", json({ systemMessage: "rk is slow.", hookSpecificOutput: {
    hookEventName: "PreToolUse", permissionDecision: "deny",
    permissionDecisionReason: "Deleting is off." } }));
  await assert.rejects(f.before(), { message: "Deleting is off." });
  assert.equal(logs.length, mark + 2); // the notice and the failed write
  await f.dispose();
});

test("start text goes to the instructions entry once per session", async () => {
  const f = await start();
  f.answer("start", "START block\n");
  await f.prompt();
  await f.prompt();
  assert.deepEqual(f.calls().map((c) => c.event), ["start", "prompt", "prompt"]);
  const entry = { sessionID: LEAD, key: "research-kit", value: "START block" };
  assert.deepEqual(f.puts, [entry]);
  const e = await f.prompt();
  assert.deepEqual(e, input("prompt", f.dir)); // the prompt text is never changed
  await f.dispose();
});

test("post-compact pointer stands in the notes until the next prompt's turn has run, "
  + "start entry rewritten", async () => {
  const f = await start();
  f.answer("start", "START one");
  f.answer("prompt", "RECALL one");
  await f.prompt();
  f.answer("post-compact", "POINTER after compaction");
  f.answer("start", "START two");
  await f.fire("event.session.compaction.ended", input("post-compact", f.dir));
  assert.equal(f.notes(), "POINTER after compaction\n\nRECALL one");
  // the turn goes on after an automatic compact: its texts stay, later ones join them
  f.answer("pre-tool", json({ hookSpecificOutput: {
    hookEventName: "PreToolUse", additionalContext: "PRE-TOOL context" } }));
  await f.before();
  assert.equal(f.notes(), "POINTER after compaction\n\nRECALL one\n\nPRE-TOOL context");
  f.answer("prompt", "RECALL two");
  await f.prompt();
  assert.equal(f.notes(), "POINTER after compaction\n\nRECALL two");
  f.answer("prompt", "RECALL three");
  await f.prompt();
  assert.equal(f.notes(), "RECALL three");
  assert.deepEqual(f.puts.map((p) => [p.key, p.value]),
    [["research-kit", "START one"], ["research-kit", "START two"]]);
  assert.deepEqual(f.calls().map((c) => c.event),
    ["start", "prompt", "post-compact", "start", "pre-tool", "prompt", "prompt"]);
  await f.dispose();
});

test("a prompt sent while a compact runs keeps its lookup", async () => {
  const f = await start();
  f.answer("prompt", "RECALL one");
  await f.prompt();
  f.answer("prompt", "RECALL two");
  await f.prompt(); // typed ahead: opencode calls the hook when it is sent
  f.answer("post-compact", "POINTER");
  await f.fire(COMPACTED, input("post-compact", f.dir));
  assert.equal(f.notes(), "POINTER\n\nRECALL two");
  await f.dispose();
});

test("a prompt between the pointer and the new start block loses nothing", async () => {
  const f = await start();
  f.answer("prompt", "RECALL one");
  await f.prompt();
  f.answer("post-compact", "POINTER");
  const go = f.hold("start");
  const compact = f.fire(COMPACTED, input("post-compact", f.dir));
  await f.called("start", 2);
  f.answer("prompt", "RECALL two");
  await f.prompt();
  f.answer("start", json({ systemMessage: "rk is slow." }));
  go();
  await compact;
  const lines = "POINTER\n\nTell the user: rk is slow.";
  assert.equal(f.notes(), `${lines}\n\nRECALL two`);
  f.answer("prompt", "RECALL three");
  await f.prompt();
  assert.equal(f.notes(), `${lines}\n\nRECALL three`);
  f.answer("prompt", "RECALL four");
  await f.prompt();
  assert.equal(f.notes(), "RECALL four");
  await f.dispose();
});

test("a compact that ends while a prompt's lookup runs: both stay, no older text",
  async () => {
    const f = await start();
    f.answer("prompt", "RECALL one");
    await f.prompt();
    f.answer("prompt", "RECALL two");
    f.answer("post-compact", "POINTER");
    const go = f.hold("prompt");
    const prompt = f.prompt();
    await f.called("prompt", 2);
    await f.fire(COMPACTED, input("post-compact", f.dir));
    go();
    await prompt;
    assert.equal(f.notes(), "POINTER\n\nRECALL two");
    await f.dispose();
  });

test("an edit's lookup during the hook after a compact stays, a second compact's "
  + "pointer replaces the first", async () => {
  const f = await start();
  f.answer("prompt", "RECALL one");
  await f.prompt();
  f.answer("post-compact", "POINTER one");
  const go = f.hold("post-compact");
  const compact = f.fire(COMPACTED, input("post-compact", f.dir));
  await f.called("post-compact", 1);
  f.answer("pre-tool", json({ hookSpecificOutput: {
    hookEventName: "PreToolUse", additionalContext: "EDIT lookup" } }));
  await f.before();
  go();
  await compact;
  assert.equal(f.notes(), "POINTER one\n\nRECALL one\n\nEDIT lookup");
  f.answer("post-compact", "POINTER two");
  await f.fire(COMPACTED, input("post-compact", f.dir));
  assert.equal(f.notes(), "POINTER two\n\nRECALL one\n\nEDIT lookup");
  f.answer("prompt", "");
  await f.prompt();
  assert.equal(f.notes(), "POINTER two");
  await f.fire(COMPACTED, input("post-compact", f.dir)); // the same text again
  assert.equal(f.notes(), "POINTER two");
  await f.prompt();
  f.answer("post-compact", "POINTER three"); // the turn still held the last pointer
  await f.fire(COMPACTED, input("post-compact", f.dir));
  assert.equal(f.notes(), "POINTER three");
  await f.dispose();
});

test("a start block not written after a compact costs no pointer", async () => {
  const f = await start();
  f.answer("start", "START block");
  f.answer("prompt", "RECALL one");
  await f.prompt();
  const put = f.entry.put;
  f.entry.put = async (a) => {
    if (a.key !== NOTES) throw new Error("no entry");
    await put(a);
  };
  f.answer("post-compact", "POINTER");
  await f.fire(COMPACTED, input("post-compact", f.dir));
  assert.equal(f.notes(), "POINTER\n\nRECALL one");
  await f.dispose();
});

test("a write that never comes back blocks no prompt and no call", async () => {
  const f = await start();
  await f.prompt();
  const put = f.entry.put;
  let late = null;
  f.entry.put = (a) => new Promise((r) => { late = () => put(a).then(r); });
  const mark = logs.length;
  f.answer("prompt", "RECALL one");
  const soon = (p) => Promise.race(
    [p.then(() => "done"), pause(8000).then(() => "stuck")]);
  assert.equal(await soon(f.prompt()), "done");
  assert.equal(logs.length, mark + 1);
  assert.match(logs.at(-1), /not written/);
  f.entry.put = put; // the writes after it work, in order
  f.answer("prompt", "RECALL two");
  assert.equal(await soon(f.prompt()), "done");
  f.answer("pre-tool", json({ systemMessage: "rk failed." }));
  assert.equal(await soon(f.before()), "done");
  const want = "RECALL two\n\nTell the user: rk failed.";
  assert.equal(f.notes(), want);
  await late(); // the lost write lands after all: its old text must not stand
  await pause(50);
  assert.equal(f.notes(), want);
  await f.dispose();
});

test("the reason of a compaction is passed on as its trigger", async () => {
  const f = await start();
  const ev = input("post-compact", f.dir);
  await f.fire("event.session.compaction.ended",
    { ...ev, data: { ...ev.data, reason: "auto" } });
  assert.equal(JSON.parse(f.calls()[0].stdin).trigger, "auto");
  await f.dispose();
});

test("an event of another directory is ignored", async () => {
  const f = await start();
  const other = fill(R["post-compact"].hook.input, folder("other"));
  await f.fire("event.session.compaction.ended", other);
  assert.deepEqual(f.calls(), []);
  assert.deepEqual(f.puts, []);
  await f.fire("event.session.compaction.ended", input("post-compact", f.dir));
  assert.deepEqual(f.calls().map((c) => c.event), ["post-compact", "start"]);
  await f.dispose();
});

test("systemMessage becomes Tell the user", async () => {
  const f = await start();
  const mark = logs.length;
  f.answer("start", json({ systemMessage: "rk is not installed.", hookSpecificOutput: {
    hookEventName: "SessionStart", additionalContext: "START without rk" } }));
  await f.prompt();
  assert.deepEqual(f.puts.map((p) => p.value), ["START without rk"]);
  assert.equal(f.notes(), "Tell the user: rk is not installed.");
  assert.equal(logs.length, mark + 1);
  f.answer("pre-tool", json({ systemMessage: "rk failed." }));
  await f.before();
  assert.equal(f.notes(),
    "Tell the user: rk is not installed.\n\nTell the user: rk failed.");
  await f.dispose();
});

test("child sessions get agent_id and no start or prompt run", async () => {
  const f = await start(sessionsOf(R["child-shell"]));
  f.answer("start", "START block");
  await f.prompt("child-prompt");
  const compaction = { ...input("pre-compact", f.dir), sessionID: CHILD };
  await f.fire("session.compaction", compaction);
  assert.deepEqual(f.calls(), []);
  assert.deepEqual(f.puts, []);
  await f.before("child-shell");
  const calls = f.calls();
  assert.deepEqual(calls.map((c) => c.event), ["pre-tool"]);
  const stdin = JSON.parse(calls[0].stdin);
  assert.equal(stdin.agent_id, CHILD);
  assert.equal(stdin.agent_type, "spike-child");
  assert.equal(stdin.parent_session_id, R["child-shell"].session.parentID);
  await f.dispose();
});

test("launcher failure lets the call through", async () => {
  const f = await start();
  let mark = logs.length;
  f.answer("pre-tool", '{"hookSpecificOutput": {"permissionDecision": "deny", "p', 1);
  await f.before();
  assert.equal((await f.evaluate()).effect, "allow");
  assert.equal(logs.length, mark + 1);
  mark = logs.length;
  f.answer("pre-tool", "{not json");
  await f.before();
  assert.equal((await f.evaluate()).effect, "allow");
  assert.equal(logs.length, mark + 1);
  assert.equal(f.notes(), "");
  mark = logs.length;
  rmSync(f.dir, { recursive: true }); // the instance folder is gone (D1)
  await f.before();
  assert.equal(logs.length, mark + 1);
  assert.match(logs.at(-1), /^\[research-kit\] /);
  await f.dispose();
});

// a stand-in <dir>/<name> that writes `word` to $FAKE_DIR/bash and runs the real bash
function fakeBash(dir, name, word) {
  mkdirSync(dir, { recursive: true });
  const file = join(dir, name);
  const text = `#!/bin/bash\necho ${word} >>"$FAKE_DIR/bash"\nexec /bin/bash "$@"\n`;
  writeFileSync(file, text, { mode: 0o755 });
  return file;
}

test("on Windows the launcher runs in Git's bash, else the log says the guards are off",
  async (t) => {
    const real = process.platform;
    const { PATH, CLAUDE_CODE_GIT_BASH_PATH: named } = process.env;
    t.after(() => {
      Object.defineProperty(process, "platform", { value: real });
      process.env.PATH = PATH;
      delete process.env.CLAUDE_CODE_GIT_BASH_PATH;
      if (named !== undefined) process.env.CLAUDE_CODE_GIT_BASH_PATH = named;
    });
    delete process.env.CLAUDE_CODE_GIT_BASH_PATH;
    const empty = folder("no-git");
    if (real === "win32") { // Git's usual install: on PATH only Git\cmd, behind WSL's bash
      const git = PATH.split(delimiter).find((d) => d && existsSync(join(d, "git.exe")));
      process.env.PATH = [join(process.env.SystemRoot, "System32"), git].join(delimiter);
      const f = await start();
      await f.before();
      assert.deepEqual(f.calls().map((c) => c.event), ["pre-tool"]);
      await f.dispose();
      console.log("left out: which of three staged files runs (a script is no bash.exe)");
      process.env.PATH = empty;
    } else {
      const git = folder("Git");
      mkdirSync(join(git, "cmd"));
      writeFileSync(join(git, "cmd", "git.exe"), "");
      fakeBash(join(git, "bin"), "bash.exe", "git");
      const wsl = dirname(fakeBash(folder("System32"), "bash", "wsl"));
      const own = fakeBash(folder("own"), "bash.exe", "own");
      const ran = async (system, path, variable = "") => {
        Object.defineProperty(process, "platform", { value: system });
        process.env.PATH = [...path, PATH].join(delimiter);
        process.env.CLAUDE_CODE_GIT_BASH_PATH = variable;
        const f = await start();
        await f.before();
        assert.equal(f.calls().length, 1);
        await f.dispose();
        return readFileSync(join(process.env.FAKE_DIR, "bash"), "utf8").trim();
      };
      const cmd = join(git, "cmd");
      assert.equal(await ran("win32", [wsl, empty, cmd]), "git");
      assert.equal(await ran("win32", [wsl, cmd], own), "own");
      assert.equal(await ran("win32", [wsl, cmd], join(empty, "bash.exe")), "git");
      assert.equal(await ran(real, [wsl, cmd], own), "wsl"); // elsewhere: bash on PATH
      Object.defineProperty(process, "platform", { value: "win32" });
      delete process.env.CLAUDE_CODE_GIT_BASH_PATH;
      process.env.PATH = empty;
    }
    const f = await start();
    const mark = logs.length;
    await f.before();
    assert.deepEqual(f.calls(), []);
    assert.equal(logs.length, mark + 1);
    assert.match(logs.at(-1), /the call goes through\. rk's guards are off: no bash of Git/);
    await f.dispose();
  });

test("compaction runs pre-compact once and pushes nothing, never sets result", async () => {
  const f = await start();
  f.answer("pre-compact", "Instructions for this summary: keep the task ids.\n");
  const e = await f.fire("session.compaction", input("pre-compact", f.dir));
  assert.deepEqual(e.system, []); // opencode's summary ignores added lines (C8)
  assert.equal("result" in e, false);
  assert.deepEqual(f.calls().map((c) => c.event), ["pre-compact"]);
  await f.dispose();
});

test("a text repeated within a turn is sent once", async () => {
  const f = await start();
  f.answer("prompt", "RECALL pointers");
  await f.prompt();
  f.answer("pre-tool", json({ systemMessage: "rk did not answer.", hookSpecificOutput: {
    hookEventName: "PreToolUse", additionalContext: "RECALL pointers" } }));
  await f.before();
  await f.before();
  assert.equal(f.notes(), "RECALL pointers\n\nTell the user: rk did not answer.");
  await f.dispose();
});

test("a child's turn is reset at its next prompt, with no launcher run", async () => {
  const f = await start(sessionsOf(R["child-shell"]));
  f.answer("pre-tool", json({ hookSpecificOutput: {
    hookEventName: "PreToolUse", additionalContext: "CHILD context" } }));
  await f.before("child-shell");
  assert.equal(f.notes(CHILD), "CHILD context");
  assert.equal(f.notes(), ""); // the lead's session has none of it
  await f.prompt("child-prompt");
  assert.equal(f.notes(CHILD), "");
  assert.deepEqual(f.calls().map((c) => c.event), ["pre-tool"]);
  await f.dispose();
});

// D-498: the newest load of a directory wins; an older load's dispose never clears it
test("reload, new load before the old dispose: the new load answers", async () => {
  const dir = folder("repo");
  const a = await start({}, dir);
  const b = await start({}, dir); // FAKE_DIR is b's now: a's calls would land there too
  await a.before(); // a is still registered until its dispose: it stays silent
  await a.fire("event.session.compaction.ended", input("post-compact", dir));
  assert.deepEqual(b.calls(), []);
  await a.dispose(); // opencode drops a's hooks with it
  b.answer("pre-tool", DENY("Deleting is off."));
  await assert.rejects(b.before(), { message: "Deleting is off." });
  assert.deepEqual(b.calls().map((c) => c.event), ["pre-tool"]);
  await b.dispose();
});

test("reload, old dispose before the new load: the new load answers", async () => {
  const dir = folder("repo");
  const a = await start({}, dir);
  await a.dispose();
  const b = await start({}, dir);
  b.answer("pre-tool", DENY("Deleting is off."));
  await assert.rejects(b.before(), { message: "Deleting is off." });
  await b.dispose();
});

test("reload with both loads registered: each call is answered once, by the newest",
  async () => {
    const f = await start(); // one ctx, so its hooks list holds both loads' hooks
    await f.prompt(); // load a: first sight, start and prompt
    const disposeA = f.dispose;
    f.dispose = await plugin.setup(f.ctx); // load b, a still registered
    await f.prompt(); // load b's first sight of the session: start again
    await f.before();
    await disposeA(); // a's hooks stay in the list; they must stay silent
    await f.before();
    assert.deepEqual(f.calls().map((c) => c.event),
      ["start", "prompt", "start", "prompt", "pre-tool", "pre-tool"]);
    await f.dispose();
  });

test("reload, the newer load disposed first: the older answers again", async () => {
  const dir = folder("repo");
  const a = await start({}, dir);
  const b = await start({}, dir);
  await b.dispose(); // opencode keeps a: it must not be left silent
  a.answer("pre-tool", DENY("Deleting is off."));
  await assert.rejects(a.before(), { message: "Deleting is off." });
  assert.deepEqual(a.calls().map((c) => c.event), ["pre-tool"]);
  await a.dispose();
});

test("reload between a call's two hooks: the newer load's evaluate keeps the ask",
  async () => {
    const dir = folder("repo");
    const a = await start({}, dir);
    a.answer("pre-tool", ASK("rk asks before this call."));
    await a.before(); // remembered by load a
    const b = await start({}, dir);
    const e = await b.evaluate(); // answered by load b
    assert.equal(e.effect, "ask");
    assert.equal(e.message, "rk asks before this call.");
    assert.equal((await b.evaluate()).effect, "allow"); // still once
    await a.dispose();
    await b.dispose();
  });
